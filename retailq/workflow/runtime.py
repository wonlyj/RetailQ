from contextlib import asynccontextmanager
from hashlib import sha256
import asyncio
import json
from pathlib import Path
import time

from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.types import Overwrite
from retailq.conversation_context.history import recover_messages,HistoryLoader
from retailq.conversation_context.repository import ContextRepository
from retailq.conversation_context.manager import ContextManager
from retailq.conversation_context.tokens import TokenEstimator,calculate_budget,validate_context_budget
from retailq.conversation_context.composition import encode_projection
from langchain_core.messages import SystemMessage
from langchain_core.utils.function_calling import convert_to_openai_tool
from retailq.tools.runtime import build_registry,ToolContext
from retailq.workflow.agent import stage_reserve
import logging
from sqlalchemy import inspect
from retailq.errors import ServiceError
from retailq.observability.tracing import TraceRuntime
from retailq.workflow.agent import AgentSteps
from retailq.workflow.classification import IntentClassifier
from retailq.workflow.contracts import TurnRef
from retailq.workflow.evidence import EvidenceSteps
from retailq.workflow.graph import build_graph,emit
from retailq.workflow.sql import write_sql
from retailq.workflow.query_processing import QuerySteps
from retailq.workflow.order_steps import OrderSteps
from retailq.workflow.demo_orders import DemoOrderProvider


class WorkflowRuntime:
    @classmethod
    @asynccontextmanager
    async def open(cls,settings,repository,chat_repository,gateway,knowledge,policy,coordinator,*,tool_system=None,trace_runtime=None):
        instance=cls()
        instance.settings,instance.repository,instance.chat_repository=settings,repository,chat_repository
        instance.gateway,instance.policy,instance.coordinator=gateway,policy,coordinator
        instance.tracing = trace_runtime if trace_runtime is not None else TraceRuntime()
        instance.knowledge_gateway = None
        if tool_system is None:
            from retailq.tools.mcp import ToolSystem
            tool_system=ToolSystem(settings)
        instance.tool_system=tool_system
        path=Path(settings.workflow_checkpoint_path)
        if not path.is_absolute():path=Path(__file__).resolve().parents[2]/path
        path=path.resolve()
        identity=[coordinator.identity[k] for k in ('mysql_host','mysql_port','mysql_database')]
        instance.identity=sha256(json.dumps(identity).encode()).hexdigest()
        def check_schema():
            with repository.database.engine.connect() as connection:
                for name in ('workflow_turns','workflow_actions'):
                    if not inspect(connection).has_table(name):
                        raise ServiceError('workflow_schema_missing',503,'请先执行第五章显式数据库迁移。')
                if not inspect(connection).has_table('conversation_summaries'):
                    raise ServiceError('context_schema_missing',503,'请先执行第七章显式会话上下文迁移。')
        await asyncio.to_thread(check_schema)
        estimator=TokenEstimator(settings)
        prompt=(Path(__file__).resolve().parents[1]/'prompts/workflow_agent.txt').read_text(encoding='utf-8')
        tools=build_registry(None,ToolContext(0,'startup'),settings,snapshot=tool_system.catalog.snapshot()).agent_tools
        schemas=[convert_to_openai_tool(t,strict=False) for t in tools]
        static_cost=estimator.messages([SystemMessage(content=prompt)],schemas)+stage_reserve(settings)
        budget=calculate_budget(settings,static_prefix_tokens=static_cost)
        logging.getLogger('retailq.context').info(json.dumps({'event':'context budget','history_tokens':budget.history_tokens,
            'layer1_tokens':budget.layer1_tokens,'layer2_tokens':budget.layer2_tokens,'breakdown':budget.breakdown},ensure_ascii=False))
        validate_context_budget(budget)
        instance.context=ContextManager(ContextRepository(repository.database),HistoryLoader(repository,chat_repository),estimator,settings)
        instance.context.static_prefix_tokens=static_cost
        from retailq.conversation_context.worker import SummaryWorker
        instance.summary_worker=SummaryWorker(instance.context.repository,gateway,coordinator,settings,estimator)
        instance.context.set_summary_scheduler(instance.summary_worker.schedule)
        lease=None
        deadline=time.monotonic()+5
        while lease is None:
            lease=coordinator.try_acquire('audit','workflow-init-'+sha256(str(path).encode()).hexdigest())
            if lease is None:
                if time.monotonic()>=deadline:raise ServiceError('workflow_checkpoint_busy',503,'检查点文件正在初始化。')
                await asyncio.sleep(.025)
        try:
            path.parent.mkdir(parents=True,exist_ok=True)
            binding=path.with_suffix(path.suffix+'.binding.json')
            if binding.exists():
                if json.loads(binding.read_text(encoding='utf-8'))!={'database':instance.identity}:
                    raise ServiceError('workflow_checkpoint_identity',409,'检查点文件已绑定其他业务库。')
            else:binding.write_text(json.dumps({'database':instance.identity}),encoding='utf-8')
        except (OSError,ValueError):
            lease.close()
            raise ServiceError('workflow_checkpoint_unavailable',503,'检查点路径不可写或绑定记录损坏。') from None
        except BaseException:
            lease.close()
            raise
        try:
            async with AsyncSqliteSaver.from_conn_string(str(path)) as saver:
                instance.saver=saver
                # Public read initializes the saver through its supported lifecycle.
                await saver.aget_tuple({'configurable':{'thread_id':'__startup__'}})
                lease.close();lease=None
                if settings.flywheel_enabled:
                    from retailq.knowledge.rag_gateway import OpenAIRAGGateway
                    instance.knowledge_gateway = OpenAIRAGGateway(settings)
                yield instance
        finally:
            try:
                await instance.summary_worker.aclose(timeout_seconds=settings.context_summary_shutdown_seconds)
            finally:
                if instance.knowledge_gateway is not None:
                    await instance.knowledge_gateway.aclose()
                if lease is not None:lease.close()

    def config_for(self,cid):
        return {'configurable':{'thread_id':self.identity+':'+str(cid)},'recursion_limit':128}

    def graph_for(self,turn):
        turn.evidence=EvidenceSteps(self.chat_repository.rag_retrieve,self.policy,self.settings,deadline=turn.deadline,
                                   policy_retrieve=self.chat_repository.retrieve_policy)
        agent=AgentSteps(self.gateway,turn.registry,self.settings,emit,repository=self.repository,
                         turn=turn.ref,deadline=turn.deadline,knowledge_gateway=self.knowledge_gateway)
        turn.agent=agent
        async def observer(value):await write_sql(self.repository.record_router_observation,turn.ref,value)
        queries=QuerySteps(self.gateway,self.settings,deadline=turn.deadline,observer=observer)
        orders=OrderSteps(DemoOrderProvider(),turn.registry,self.repository,turn.ref,deadline=turn.deadline,emit=emit)
        return build_graph(agent,IntentClassifier(self.gateway,self.settings,deadline=turn.deadline,observer=observer),turn.evidence,
                           self.repository,self.saver,query_steps=queries,order_steps=orders,
                           callbacks=self.tracing.callbacks)

    async def snapshot(self,cid):
        return await build_graph(None,None,None,None,self.saver).aget_state(self.config_for(cid))

    async def rebase(self,turn,history):
        # graph is request-local but its fixed topology/thread identity is stable.
        graph=turn.graph
        config=self.config_for(turn.ref.conversation_id)
        old=await graph.aget_state(config)
        if old.values and old.next:
            previous=old.values
            if previous.get('turn_id') and previous['turn_id']!=turn.ref.turn_id:
                ref=TurnRef(previous['turn_id'],previous['conversation_id'],previous['user_message_id'])
                await write_sql(self.repository.mark_terminal,ref,'interrupted','previous_run_incomplete')
            await graph.aupdate_state(config,{'status':'interrupted','actions':[]},as_node='log')
            if (await graph.aget_state(config)).next:
                raise ServiceError('workflow_recovery_required',409,'旧轮次尚未安全结束，请核查。')
        complete=list(recover_messages(history))
        if old.values.get('context_schema_version')!=7:
            messages=Overwrite(value=complete)
        else:
            prior=old.values.get('messages',[])
            known={message.id:message for message in prior}
            expected_ids=[message.id for message in complete]
            prior_ids=[message.id for message in prior]
            if not set(prior_ids).issubset(expected_ids):
                raise ServiceError('context_history_conflict',409,'检查点包含持久历史中不存在的原文，请核查；未删除消息。')
            if expected_ids[:len(prior_ids)]!=prior_ids:
                # Recovery of an actual SQL/checkpoint gap, never routine trimming.
                complete=[known.get(message.id,message) for message in complete]
                messages=Overwrite(value=complete)
                logging.getLogger('retailq.context').info(json.dumps({'event':'context repair',
                    'conversation_id':turn.ref.conversation_id,'user_id':turn.user_id,'prior_count':len(prior),'restored_count':len(complete)},ensure_ascii=False))
            else:messages=[message for message in complete if message.id not in known]
        static_cost=self.context.estimator.messages([SystemMessage(content=turn.agent.prompt)],turn.agent.schemas)+stage_reserve(self.settings)
        projection=await self.context.prepare(turn.ref.conversation_id,turn.user_id,
            state={'messages':complete},current_user_message_id=turn.ref.user_message_id,static_prefix_tokens=static_cost)
        from dataclasses import asdict
        from retailq.workflow.ticket_requests import resolve_ticket_request,request_messages
        request=resolve_ticket_request(request_messages(complete))
        turn.prepared=type(turn.prepared)(input_tokens_estimate=self.context.estimator.messages([
            *projection.layer2_messages,*projection.layer1_messages,*projection.current_messages]),
            dropped_history_messages=len(complete)-len(projection.layer1_messages)-len(projection.layer2_messages)-len(projection.current_messages))
        return {'turn_id':turn.ref.turn_id,'user_message_id':turn.ref.user_message_id,
            'conversation_id':turn.ref.conversation_id,'user_id':turn.user_id,'raw_question':turn.raw_question,
            'resolved_question':turn.raw_question,'messages':messages,
            'context_schema_version':7,'context_snapshot':{'snapshot_id':projection.snapshot_id},'context_projection':encode_projection(projection),
            'static_prefix_tokens':static_cost,'tool_schema_tokens':turn.agent.schema_cost,
            'tool_capabilities':[{'name':tool.name,'description':tool.description} for tool in turn.agent.tools],
            'ticket_request':asdict(request) if request else None,'event_ids':[], 'intent':'','route':'',
            'evidence':{},'retrieved_chunks':None,'knowledge_bundle':None,'knowledge_refusal_reason':None,
            'gate':None,'agent':{},'answer':'','finish_reason':None,'actions':[],
            'final_message_id':None,'trace':[],'status':'active','router_version':6,'confidence':0,
            'preprocess_calls':{},'query_plan':{},'queries':[],'policy_mode':None,'order_id':None,
            'order_options':[],'order_snapshot':{},'order_selection':None,'remaining_active_seconds':self.settings.workflow_turn_timeout_seconds}
