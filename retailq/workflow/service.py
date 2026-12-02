import asyncio
from contextlib import aclosing
from dataclasses import dataclass
from functools import partial
import json
import logging
from pathlib import Path
import time
from types import SimpleNamespace
from langgraph.types import Command

import anyio
from langchain_core.messages import AIMessage,HumanMessage
from langchain_core.utils.function_calling import convert_to_openai_tool
from retailq.api.sources import public_citation
from retailq.context import prepare_tool_chat
from retailq.errors import ServiceError
from retailq.gateway import public_error
from retailq.observability.tracing import TraceRuntime
from retailq.services.chat import ChatEvent
from retailq.tools.runtime import ToolContext,build_registry
from retailq.workflow.agent import stage_reserve
from retailq.workflow.sql import write_sql
from retailq.workflow.contracts import TurnRef
from retailq.workflow.pending import PendingTurns,pending_from_snapshot,public_pending,recovery_error
from retailq.workflow.query_processing import resolve_output_cap
from retailq.workflow.ticket_receipts import committed_ticket

logger=logging.getLogger('retailq.workflow')


@dataclass
class PreparedWorkflowTurn:
    ref: object
    user_id: str
    raw_question: str
    prepared: object
    registry: object
    lease: object
    deadline: float
    graph: object=None
    state: object=None
    evidence: object=None
    agent: object=None
    released: bool=False
    replay_state: object=None

    @property
    def conversation_id(self):return self.ref.conversation_id


class WorkflowChatService:
    def __init__(self,runtime):
        self.runtime=runtime
        self.repository=runtime.chat_repository
        self.workflow_repository=runtime.repository
        self.gateway,self.settings,self.coordinator=runtime.gateway,runtime.settings,runtime.coordinator
        self.tracing = getattr(runtime, 'tracing', None) or TraceRuntime()
        self.busy=set();self.background=set()
        self.prompt=(Path(__file__).resolve().parents[1]/'prompts/workflow_agent.txt').read_text(encoding='utf-8')
        self.pending_turns=PendingTurns(self.workflow_repository,runtime)

    async def _write(self,fn,*args,**kwargs):
        return await write_sql(fn,*args,**kwargs)

    async def prepare(self,body):
        cid=body.conversation_id;lease=None;turn=None;ref=None
        try:
            resolve_output_cap(body.message,self.settings)
            if self.runtime.context.estimator.text(body.message)>self.settings.max_user_input_tokens:
                raise ServiceError('user_input_budget_exceeded',422,'当前问题超出单轮输入上限，请缩短问题。')
            if cid is not None:
                if cid in self.busy: raise ServiceError('conversation_busy',409,'该会话仍在处理上一轮，请稍后再试。')
                lease=self.coordinator.try_acquire('conversation',str(cid))
                if lease is None:raise ServiceError('conversation_busy',409,'该会话仍在处理上一轮，请稍后再试。')
                if await self.pending_turns.read(cid,body.user_id):
                    raise ServiceError('pending_order_selection',409,'请先处理当前确认卡片或取消，再发送新消息。')
                await self._write(self.workflow_repository.interrupt_active,cid,body.user_id)
            context=ToolContext(cid or 0,body.user_id,raw_question=body.message)
            snapshot=await self.runtime.tool_system.discover(context)
            registry=build_registry(self.repository,context,self.settings,snapshot=snapshot,audit=self.runtime.tool_system.audit)
            prepared=SimpleNamespace(input_tokens_estimate=0,dropped_history_messages=0)
            def start_turn():
                nonlocal ref
                ref=self.workflow_repository.start_turn(body)
                return ref
            await self._write(start_turn)
            cid=ref.conversation_id
            if lease is None:
                lease=self.coordinator.try_acquire('conversation',str(cid))
                if lease is None:raise ServiceError('conversation_busy',409,'该会话正在处理。')
            self.busy.add(cid)
            registry.context.conversation_id=cid
            registry.context.turn_id=ref.turn_id
            registry.context.user_message_id=ref.user_message_id
            turn=PreparedWorkflowTurn(ref,body.user_id,body.message,prepared,registry,lease,
                                      time.monotonic()+self.settings.workflow_turn_timeout_seconds)
            turn.graph=self.runtime.graph_for(turn)
            from retailq.conversation_context.history import HistoryLoader
            full_history=await asyncio.to_thread(HistoryLoader(self.workflow_repository,self.repository).load,cid,body.user_id)
            turn.state=await self.runtime.rebase(turn,full_history)
            return turn
        except BaseException as exc:
            try:
                if ref is not None:
                    await self._write(self.workflow_repository.mark_terminal,ref,
                        'interrupted' if isinstance(exc,asyncio.CancelledError) else 'failed',
                        getattr(exc,'code','workflow_prepare_failed'))
            finally:
                if lease is not None:lease.close()
                if cid is not None:self.busy.discard(cid)
            raise

    async def pending(self,cid,user_id):
        lease=self.coordinator.try_acquire('conversation',str(cid))
        if lease is None:raise ServiceError('conversation_busy',409,'该会话正在处理，请稍后核查。')
        try:return public_pending(await self.pending_turns.read(cid,user_id))
        finally:lease.close()

    async def turn_status(self,cid,turn_id,user_id):
        row=await self._write(self.workflow_repository.get_turn,turn_id,user_id)
        if row['conversation_id']!=cid:raise ServiceError('workflow_turn_not_found',404,'运行不存在。')
        lease=self.coordinator.try_acquire('conversation',str(cid))
        if lease is not None:
            try:
                if row['status'] in ('active','waiting_order','waiting_ticket'):
                    pending=await self.pending_turns.read(cid,user_id)
                    if pending is None and row['status']=='active':
                        snapshot=await self.runtime.snapshot(cid)
                        if snapshot.values.get('turn_id')==turn_id and snapshot.next:
                            await self._write(self.workflow_repository.mark_terminal,TurnRef(turn_id,cid,row['user_message_id']),
                                              'failed','resume_execution_incomplete')
                    row=await self._write(self.workflow_repository.get_turn,turn_id,user_id)
            finally:lease.close()
        answer=row['payload'].get('final',{}).get('answer')
        pending=row['payload'].get('pending',{})
        number=committed_ticket(row['payload'],pending['interrupt_id']) if pending.get('kind')=='ticket_preview' else None
        return {'turn_id':turn_id,'status':'completed' if number else row['status'],'message_id':row['final_message_id'],
                'answer':answer or (f'已创建工单，工单号：{number}。' if number else None)}

    async def prepare_resume(self,cid,turn_id,body):
        lease=self.coordinator.try_acquire('conversation',str(cid));turn=None
        if lease is None:raise ServiceError('conversation_busy',409,'该会话仍在处理，请先核查运行状态。')
        try:
            row=await self._write(self.workflow_repository.get_turn,turn_id,body.user_id)
            if row['conversation_id']!=cid:raise ServiceError('workflow_turn_not_found',404,'运行不存在。')
            ref=TurnRef(turn_id,cid,row['user_message_id'])
            completed=row['status'] in ('completed','limited','cancelled')
            if not completed and getattr(body,'confirm',False):
                number=committed_ticket(row['payload'],body.interrupt_id,request_key=body.request_key,selection=body.selection())
                active_snapshot=await self.runtime.snapshot(cid) if number else None
                if number and not active_snapshot.interrupts:
                    registry=build_registry(self.repository,ToolContext(cid,body.user_id),self.settings,
                        snapshot=self.runtime.tool_system.catalog.snapshot(),audit=self.runtime.tool_system.audit)
                    turn=PreparedWorkflowTurn(ref,body.user_id,row['raw_question'],
                        SimpleNamespace(input_tokens_estimate=0,dropped_history_messages=0),registry,lease,
                        time.monotonic()+self.settings.workflow_turn_timeout_seconds)
                    turn.replay_state={'answer':f'已创建工单，工单号：{number}。','status':'completed','receipt_only':True}
                    self.busy.add(cid)
                    return turn
            remaining=0
            if not completed:
                pending=await self.pending_turns.read(cid,body.user_id)
                if pending is None or pending['turn_id']!=turn_id or pending['interrupt_id']!=body.interrupt_id:
                    raise recovery_error()
                if not body.cancel:
                    if pending.get('kind')=='ticket_preview':
                        if getattr(body,'confirm',False) is not True:
                            raise ServiceError('ticket_confirmation_invalid',409,'请确认当前工单预览。')
                    elif getattr(body,'order_id',None) not in {o['order_id'] for o in pending['options']}:
                        raise ServiceError('order_selection_invalid',409,'请选择当前卡片中的订单。')
                refreshed=await self._write(self.workflow_repository.get_turn,turn_id,body.user_id)
                remaining=min(pending['pause_budget']['remaining_active_seconds'],refreshed['payload']['remaining_active_seconds'])
                if remaining<=0 and not body.cancel:raise ServiceError('workflow_timeout',409,'本轮执行时间已耗尽，请取消后重试。')
                if body.cancel:remaining=max(remaining,5)  # Cleanup only; graph cannot enter model/business nodes.
            claim=await self._write(self.workflow_repository.claim_resume,ref,body.user_id,body.interrupt_id,body.request_key,body.selection())
            context=ToolContext(cid,body.user_id,raw_question=row['raw_question'],turn_id=turn_id,user_message_id=ref.user_message_id)
            registry=build_registry(self.repository,context,self.settings,
                snapshot=await self.runtime.tool_system.discover(context),audit=self.runtime.tool_system.audit)
            turn=PreparedWorkflowTurn(ref,body.user_id,row['raw_question'],SimpleNamespace(input_tokens_estimate=0,dropped_history_messages=0),
                registry,lease,time.monotonic()+remaining)
            if claim['completed']:
                turn.replay_state={**row['payload'].get('final',{}),'final_message_id':row['final_message_id'],
                                   'status':row['status'],'finish_reason':'stop'}
                turn.deadline=time.monotonic()+self.settings.workflow_turn_timeout_seconds
            else:
                turn.graph=self.runtime.graph_for(turn);turn.state=Command(resume=body.selection())
            self.busy.add(cid)
            return turn
        except BaseException:
            lease.close();raise

    async def stream(self,turn):
        yield ChatEvent('meta',{'conversation_id':turn.conversation_id,'turn_id':turn.ref.turn_id,
            'replayed':turn.replay_state is not None,
            'input_tokens_estimate':turn.prepared.input_tokens_estimate,
            'dropped_history_messages':turn.prepared.dropped_history_messages})
        config=self.runtime.config_for(turn.conversation_id)
        try:
            async with asyncio.timeout(max(0,turn.deadline-time.monotonic())):
                if turn.replay_state is not None:
                    state=turn.replay_state
                    if state['status']!='cancelled':yield ChatEvent('token',{'text':state['answer']})
                    if state.get('receipt_only'):
                        await self.release(turn)
                        yield ChatEvent('done',{'finish_reason':'stop'})
                        return
                else:
                    async with aclosing(self._graph_events(turn,config)) as stream:
                        async for event in stream:yield ChatEvent(event['event'],event['data'])
                    snapshot=await turn.graph.aget_state(config);state=snapshot.values
                    pending=await self.pending_turns.reconcile(turn.ref,snapshot)
                    if pending is not None:
                        yield ChatEvent('ticket_preview' if pending.get('kind')=='ticket_preview' else 'order_selector',public_pending(pending))
                        await self.release(turn)
                        yield ChatEvent('paused',{k:pending[k] for k in ('conversation_id','turn_id','interrupt_id')})
                        return
                    if snapshot.next:raise ServiceError('workflow_incomplete',502,'工作流尚未完整结束。')
                if state.get('status')=='cancelled':
                    await self.release(turn)
                    yield ChatEvent('cancelled',{'conversation_id':turn.conversation_id,'turn_id':turn.ref.turn_id});return
                if state.get('finish_reason')=='length':
                    await self.release(turn)
                    yield ChatEvent('done',{'finish_reason':'length'});return
                if not state.get('final_message_id'):raise ServiceError('workflow_incomplete',502,'答复尚未保存。')
                if state.get('evidence',{}).get('citations'):
                    citations=await asyncio.to_thread(self.workflow_repository.load_citations,turn.conversation_id,
                                                       turn.user_id,'wf_'+turn.ref.turn_id)
                    yield ChatEvent('sources',{'message_id':str(state['final_message_id']),'turn_id':turn.ref.turn_id,
                        'citations':[public_citation(c).model_dump() for c in citations]})
                actions=await asyncio.to_thread(self.workflow_repository.list_actions,turn.conversation_id,turn.user_id,state['final_message_id'])
                yield ChatEvent('actions',{'message_id':str(state['final_message_id']),'turn_id':turn.ref.turn_id,
                                           'conversation_id':turn.conversation_id,'actions':list(actions)})
                logger.info(json.dumps({'turn_id':turn.ref.turn_id,'conversation_id':turn.conversation_id,
                    'event':'complete','status':state.get('status'),'intent':state.get('intent'),'route':state.get('route'),
                    'tool_steps':state.get('agent',{}).get('step',0),'model_calls':state.get('agent',{}).get('model_calls',0),
                    'usage':state.get('agent',{}).get('usage')},ensure_ascii=False))
                if turn.replay_state is None:
                    task=asyncio.create_task(self._after_turn(turn,state))
                    self.background.add(task);task.add_done_callback(self.background.discard)
                await self.release(turn)
                yield ChatEvent('done',{'finish_reason':'stop'})
        except asyncio.CancelledError:
            if not await self._has_pause(turn):await self._write(self.workflow_repository.mark_terminal,turn.ref,'interrupted','client_disconnected')
            raise
        except Exception as exc:
            error=public_error(exc)
            if not await self._has_pause(turn):await self._write(self.workflow_repository.mark_terminal,turn.ref,'failed',error.code)
            logger.info(json.dumps({'event':'error','turn_id':turn.ref.turn_id,'code':error.code}))
            yield ChatEvent('error',{'code':error.code,'message':error.public_message})

    async def _after_turn(self,turn,state):
        try:await self.runtime.context.after_turn(turn.conversation_id,turn.user_id,state=state)
        except Exception as exc:
            logger.info(json.dumps({'event':'summary check fail','conversation_id':turn.conversation_id,'error_type':type(exc).__name__}))

    async def _has_pause(self,turn):
        if turn.replay_state is not None:return False
        snapshot=await self.runtime.snapshot(turn.conversation_id)
        pending=pending_from_snapshot(snapshot,self.settings.workflow_turn_timeout_seconds)
        return pending is not None and pending['turn_id']==turn.ref.turn_id

    async def _graph_events(self,turn,config):
        # Cancelling the producer task propagates cancellation into graph nodes.
        # Merely aclosing an astream suspended at a custom yield can leave its
        # model node running until the upstream timeout. Keep backpressure bounded.
        queue=asyncio.Queue(maxsize=1)
        async def produce():
            try:
                phase = 'resume' if isinstance(turn.state, Command) else 'chat'
                prior = {}
                if phase == 'resume' and self.tracing.client is not None:
                    prior = (await turn.graph.aget_state(config)).values
                    if prior.get('turn_id') != turn.ref.turn_id:
                        prior = {}
                with self.tracing.turn(turn.ref.turn_id, conversation_id=turn.conversation_id, phase=phase,
                                       intent=prior.get('intent'), confidence=prior.get('confidence')):
                    async with aclosing(turn.graph.astream(turn.state,config,stream_mode='custom',durability='sync')) as stream:
                        async for event in stream:await queue.put(event)
            except Exception as exc:await queue.put(exc)
            await queue.put(None)
        task=asyncio.create_task(produce())
        try:
            while True:
                item=await queue.get()
                if item is None:break
                if isinstance(item,Exception):raise item
                yield item
        finally:
            task.cancel()
            with anyio.CancelScope(shield=True):await asyncio.gather(task,return_exceptions=True)

    async def release(self,turn):
        if turn.released:return
        turn.released=True
        async def settle():
            try:
                await turn.registry.drain()
                if turn.evidence is not None:await turn.evidence.drain()
                if turn.replay_state is None:
                    snapshot=await self.runtime.snapshot(turn.conversation_id)
                    if not await self.pending_turns.reconcile(turn.ref,snapshot):
                        await self._write(self.workflow_repository.mark_terminal,turn.ref,'interrupted','request_ended')
            finally:
                self.busy.discard(turn.conversation_id);turn.lease.close()
        if turn.registry.pending or (turn.evidence and turn.evidence.pending):
            task=asyncio.create_task(settle());self.background.add(task);task.add_done_callback(self.background.discard)
        else:await settle()

    async def aclose(self):
        if self.background:await asyncio.gather(*list(self.background),return_exceptions=True)
