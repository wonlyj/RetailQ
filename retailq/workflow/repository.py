"""MySQL facts and atomic finalization, independent of graph checkpoint storage."""
from hashlib import sha256
import json
from uuid import uuid4

from pydantic import ValidationError
from langchain_core.messages import AIMessage,HumanMessage,ToolMessage
from sqlalchemy import select,text
from retailq.api.source_schemas import CitationRecord
from retailq.context import history_turns
from retailq.errors import ServiceError
from retailq.models import Conversation,Message
from retailq.repositories import ChatRepository,MessageRecord,database_errors
from retailq.knowledge.rag_models import LowConfidenceQuestion
from retailq.workflow.contracts import FinalizedTurn,TurnRef,TicketActionResult
from retailq.workflow.models import WorkflowAction,WorkflowTurn


def digest(value):
    return sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode('utf-8')).hexdigest()


def action_view(action,binding=None):
    result={'action_id':action.action_id,'kind':action.kind,'status':action.status,
            'origin_assistant_message_id':str(action.origin_assistant_message_id),'result':action.result}
    if binding:
        from retailq.workflow.refunds import REFUND_REASONS
        result.update(subtype='refund',order_id=binding['order_id'],reason_options=list(REFUND_REASONS))
    return result


class WorkflowRepository:
    def __init__(self,database): self.database = database

    @database_errors
    def record_router_observation(self,turn,observation):
        with self.database.sessions.begin() as session:
            row=self._turn(session,turn,None)
            calls={**row.payload.get('router_calls',{})}
            key=observation['call_id'];prior=calls.get(key,{})
            if prior and prior['stage']!=observation['stage']:raise ValueError('router call identity conflict')
            if observation['phase']=='raw' and 'raw_content' in prior and prior['raw_content']!=observation['raw_content']:
                raise ValueError('router raw conflict')
            calls[key]={**prior,**observation}
            row.payload={**row.payload,'router_calls':calls}

    @database_errors
    def load_tool_outcome(self,turn,call_id):
        from retailq.conversation_context.audit import ReceiptAudit
        with self.database.sessions() as session:
            row=self._turn(session,turn,None)
            return row.payload.get('tool_results',{}).get(call_id) or ReceiptAudit.load_in_session(session,turn.conversation_id,call_id)

    @database_errors
    def latest_turn(self,cid,user_id):
        with self.database.sessions() as session:
            ChatRepository._owned(session,cid,user_id)
            row=session.scalar(select(WorkflowTurn).where(WorkflowTurn.conversation_id==cid).order_by(WorkflowTurn.created_at.desc(),WorkflowTurn.user_message_id.desc()).limit(1))
            return {'turn_id':row.turn_id,'user_message_id':row.user_message_id,'status':row.status,'payload':row.payload} if row else None

    @database_errors
    def save_pending(self,turn,user_id,pending,remaining_seconds):
        with self.database.sessions.begin() as session:
            row=self._turn(session,turn,user_id)
            if row.final_message_id is not None or row.status not in ('active','waiting_order','waiting_ticket'):raise ServiceError('workflow_resume_conflict',409,'该轮无法继续确认。')
            prior=row.payload.get('pending',{})
            if prior.get('interrupt_id')==pending['interrupt_id']:
                remaining_seconds=min(remaining_seconds,row.payload.get('remaining_active_seconds',remaining_seconds))
            row.status='waiting_ticket' if pending.get('kind')=='ticket_preview' else 'waiting_order'
            row.payload={**row.payload,'pending':pending,'remaining_active_seconds':remaining_seconds}

    @database_errors
    def cancel_pending(self,turn,user_id,interrupt_id):
        with self.database.sessions.begin() as session:
            row=self._turn(session,turn,user_id)
            if row.status=='cancelled':return
            if row.payload.get('pending',{}).get('interrupt_id')!=interrupt_id:raise ServiceError('workflow_resume_conflict',409,'该订单选择已过期。')
            row.status='cancelled';row.payload={**row.payload,'cancelled':True}

    @database_errors
    def claim_resume(self,turn,user_id,interrupt_id,request_key,selection):
        with self.database.sessions.begin() as session:
            row=self._turn(session,turn,user_id)
            claim={'interrupt_id':interrupt_id,'request_key':request_key,'selection':selection}
            claims={**row.payload.get('resume_claims',{})}
            legacy=row.payload.get('resume_claim')
            if legacy:claims.setdefault(legacy['interrupt_id'],legacy)
            prior=claims.get(interrupt_id)
            if prior is not None and prior!=claim:raise ServiceError('workflow_resume_conflict',409,'该选择请求已提交其他内容，请核查原结果。')
            if row.status in ('completed','limited','cancelled'):
                if prior!=claim:raise ServiceError('workflow_resume_conflict',409,'该订单选择已经结束。')
                return {'is_new':False,'completed':True}
            if row.status not in ('active','waiting_order','waiting_ticket') or row.payload.get('pending',{}).get('interrupt_id')!=interrupt_id:
                raise ServiceError('workflow_resume_conflict',409,'该订单选择已过期。')
            claims[interrupt_id]=claim
            row.status='active';row.payload={**row.payload,'resume_claim':claim,'resume_claims':claims}
            return {'is_new':prior is None,'completed':False}

    @database_errors
    def start_turn(self,body):
        with self.database.sessions.begin() as session:
            cid = body.conversation_id
            if cid is None:
                conversation = Conversation(user_id=body.user_id)
                session.add(conversation); session.flush(); cid = conversation.id
                for item in body.history: session.add(Message(conversation_id=cid,role=item.role,content=item.content))
            else: ChatRepository._owned(session,cid,body.user_id,lock=True)
            user = Message(conversation_id=cid,role='user',content=body.message)
            session.add(user); session.flush()
            turn = WorkflowTurn(turn_id=uuid4().hex,conversation_id=cid,user_message_id=user.id,payload={})
            session.add(turn); session.flush()
            from retailq.conversation_context.audit import ReceiptAudit
            ReceiptAudit(self.database).bind_late_events(session,cid=cid,user_id=body.user_id,
                target_turn_id=turn.turn_id,target_user_message_id=user.id)
            return TurnRef(turn.turn_id,cid,user.id)

    def _turn(self,session,turn,user_id,*,lock=True):
        conversation=session.scalar(select(Conversation).where(Conversation.id==turn.conversation_id).with_for_update())
        if conversation is None:raise ServiceError('conversation_not_found',404,'会话不存在。')
        row = session.scalar(select(WorkflowTurn).where(WorkflowTurn.turn_id==turn.turn_id).with_for_update())
        if row is None or row.conversation_id!=turn.conversation_id or row.user_message_id!=turn.user_message_id:
            raise ServiceError('workflow_turn_not_found',404,'工作流轮次不存在。')
        if user_id is not None: ChatRepository._owned(session,row.conversation_id,user_id,lock=lock)
        return row

    @database_errors
    def get_turn(self,turn_id,user_id):
        with self.database.sessions() as session:
            row = session.get(WorkflowTurn,turn_id)
            if row is None: raise ServiceError('workflow_turn_not_found',404,'工作流轮次不存在。')
            ChatRepository._owned(session,row.conversation_id,user_id)
            return {'turn_id':row.turn_id,'conversation_id':row.conversation_id,'user_message_id':row.user_message_id,
                    'final_message_id':row.final_message_id,'status':row.status,'payload':row.payload,
                    'raw_question':session.get(Message,row.user_message_id).content}

    @database_errors
    def load_projection(self,cid,user_id,*,before_message_id=None):
        from retailq.conversation_context.audit import action_fact
        with self.database.sessions() as session:
            ChatRepository._owned(session,cid,user_id)
            statement=select(Message).where(Message.conversation_id==cid).order_by(Message.id)
            if before_message_id is not None:statement=statement.where(Message.id<before_message_id)
            rows=session.scalars(statement).all()
            actions=session.scalars(select(WorkflowAction).join(WorkflowTurn).where(WorkflowTurn.conversation_id==cid)).all()
            request_ids={a.request_message_id for a in actions if a.request_message_id is not None}
            action_call_ids={a.tool_call_id for a in actions}
            records=[MessageRecord(r.id,cid,r.role,r.content,r.tool_calls,r.tool_call_id,r.created_at) for r in rows
                     if r.id not in request_ids and not (r.role=='tool' and r.tool_call_id in action_call_ids)]
            groups=[]
            for record in records:
                if record.role=='user':groups.append([record])
                elif groups:groups[-1].append(record)
            receipts=[r for r in records if r.role=='tool']
            workflows={t.user_message_id:t for t in session.scalars(select(WorkflowTurn).where(WorkflowTurn.conversation_id==cid)).all()}
            turns=[]
            for group in groups:
                workflow=workflows.get(group[0].id)
                requests=workflow.payload.get('tool_requests',{}) if workflow else {}
                if requests and all(isinstance(r,dict) for r in requests.values()):
                    messages=[HumanMessage(content=group[0].content or '')]
                    results=workflow.payload.get('tool_results',{})
                    order=workflow.payload.get('tool_order',list(requests))
                    if any(call_id not in results for call_id in order):continue
                    for call_id in order:
                        request=requests[call_id];call=request['call']
                        messages.extend([AIMessage(content=request['content'],tool_calls=[call]),
                            ToolMessage(content=json.dumps(results[call_id],ensure_ascii=False),tool_call_id=call_id,name=call['name'])])
                    messages.extend(AIMessage(content=r.content) for r in group[1:] if r.role=='assistant' and r.content and not r.tool_calls)
                    if len(messages)>1:turns.append(messages)
                else:
                    turns.extend(history_turns([*group,*receipts]))
            for action in actions:
                if action.status!='offered' and turns:turns[-1].append(action_fact(session,action))
            return turns

    @database_errors
    def record_tool_request(self,turn,selection):
        if len(selection.tool_calls)!=1:raise ValueError('one tool per step required')
        call=selection.tool_calls[0]
        request={'content':selection.content or '', 'call':call}
        with self.database.sessions.begin() as session:
            row=self._turn(session,turn,None)
            requests={**row.payload.get('tool_requests',{})}
            if call['id'] in requests:
                old=requests[call['id']]
                if isinstance(old,int):
                    prior=session.get(Message,old)
                    expected={'id':call['id'],'type':'function','function':{'name':call['name'],'arguments':json.dumps(call['args'],ensure_ascii=False)}}
                    valid=prior is not None and prior.tool_calls==[expected]
                else:valid=old==request
                if not valid:raise ServiceError('workflow_tool_conflict',409,'工具申请身份冲突。')
                return call['id']
            prior_turns=session.scalars(select(WorkflowTurn).where(WorkflowTurn.conversation_id==turn.conversation_id)).all()
            old_messages=session.scalars(select(Message).where(Message.conversation_id==turn.conversation_id,Message.tool_calls.is_not(None))).all()
            action_id=session.scalar(select(WorkflowAction.action_id).join(WorkflowTurn).where(
                WorkflowTurn.conversation_id==turn.conversation_id,WorkflowAction.tool_call_id==call['id']).limit(1))
            if action_id is not None or any(call['id'] in old.payload.get('tool_requests',{}) for old in prior_turns) or any(c.get('id')==call['id'] for m in old_messages for c in (m.tool_calls or [])):
                raise ServiceError('reused_tool_call_id',502,'工具申请ID已使用，未执行。')
            requests[call['id']]=request
            row.payload={**row.payload,'tool_requests':requests,'tool_order':[*row.payload.get('tool_order',[]),call['id']]}
            return call['id']

    @database_errors
    def record_tool_result(self,turn,call_id,payload):
        from retailq.conversation_context.audit import ReceiptAudit
        with self.database.sessions.begin() as session:
            row=self._turn(session,turn,None)
            if call_id not in row.payload.get('tool_requests',{}):raise ServiceError('missing_tool_request',409,'缺少工具申请。')
            if call_id in row.payload.get('chat_confirmations',{}):
                existing=row.payload.get('tool_results',{}).get(call_id)
            else:
                existing=ReceiptAudit.load_in_session(session,turn.conversation_id,call_id)
            if existing is not None and existing!=payload:raise ServiceError('workflow_tool_conflict',409,'工具回执身份冲突。')
            row.payload={**row.payload,'tool_results':{**row.payload.get('tool_results',{}),call_id:payload},
                         'tool_result_contents':{**row.payload.get('tool_result_contents',{}),call_id:json.dumps(payload,ensure_ascii=False)}}
            return call_id

    def _create_actions(self,session,row,message_id,actions,state=None):
        bindings={}
        for kind in actions:
            identity=uuid4().hex
            session.add(WorkflowAction(action_id=identity,turn_id=row.turn_id,origin_assistant_message_id=message_id,
                                       kind=kind,tool_call_id='wa_'+identity))
            if (state and kind=='ticket' and state.get('route')=='core' and state.get('intent')=='退款退货'
                    and state.get('order_id') and (state.get('gate') or {}).get('allowed') is True):
                bindings[identity]={'subtype':'refund','order_id':state['order_id'],'source_turn':row.turn_id}
        if bindings:row.payload={**row.payload,'ticket_bindings':bindings}
        session.flush()

    @database_errors
    def finalize(self,turn,state):
        final={key:state.get(key) for key in ('answer','status','actions','gate','evidence')}
        refusal = state.get('knowledge_refusal_reason') if state.get('route') == 'knowledge' else None
        if refusal:
            final['knowledge_refusal_reason'] = refusal
        if not isinstance(final['answer'],str) or not final['answer'].strip() or final['status'] not in ('completed','limited'):
            raise ValueError('incomplete workflow answer')
        actions=final['actions'] or []
        if not isinstance(actions,list) or any(a not in ('handoff','ticket') for a in actions) or len(set(actions))!=len(actions):
            raise ValueError('invalid actions')
        with self.database.sessions.begin() as session:
            # MySQL's binary JSON can round a double by one ULP. Hash the
            # representation actually persisted, including on duplicate calls.
            final=json.loads(session.scalar(text('SELECT CAST(:payload AS JSON)'),
                {'payload':json.dumps(final,ensure_ascii=False,allow_nan=False)}))
            final_hash=digest(final)
            row=self._turn(session,turn,state['user_id'])
            if row.final_message_id is not None:
                if row.payload.get('final_hash')!=final_hash:
                    raise ServiceError('workflow_result_conflict',409,'该轮已保存不同结果，未重复提交。')
                message_id=row.final_message_id
            else:
                message=Message(conversation_id=turn.conversation_id,role='assistant',content=final['answer'])
                session.add(message);session.flush();message_id=message.id
                gate=final['gate'] or {}; pool_id=None
                refused_retrieval = gate.get('allowed') is False
                if refused_retrieval or refusal:
                    user=session.get(Message,turn.user_message_id)
                    source, reason = ('retrieval_low_conf', gate.get('reason') or '检索证据不足') if refused_retrieval else (
                        'self_check', refusal,
                    )
                    pool=LowConfidenceQuestion(conversation_id=turn.conversation_id,raw_question=user.content,
                                               source=source,reason=reason)
                    if state.get('retrieved_chunks') is not None:
                        pool.retrieved_chunks=state['retrieved_chunks']
                    session.add(pool);session.flush();pool_id=pool.id
                self._create_actions(session,row,message_id,actions,state)
                row.final_message_id=message_id;row.status=final['status']
                row.payload={**row.payload,'final_hash':final_hash,'final':final,'low_confidence_question_id':pool_id,
                             'usage':state.get('agent',{}).get('usage'), 'trace':state.get('trace',[]),
                             'intent':state.get('intent'),'route':state.get('route')}
                row.payload={**row.payload,'router_audit':{k:state.get(k) for k in ('resolved_question','confidence','query_plan','queries','order_id','order_snapshot','policy_mode','preprocess_calls')}}
                if state.get('retrieved_chunks') is not None or (
                        'retrieved_chunks' in state and state.get('route') in ('business','smalltalk','complaint','other')):
                    row.payload={**row.payload,'retrieved_chunks':state['retrieved_chunks']}
            saved=session.scalars(select(WorkflowAction).where(WorkflowAction.turn_id==row.turn_id).order_by(WorkflowAction.created_at,WorkflowAction.action_id)).all()
            return FinalizedTurn(row.turn_id,message_id,'wf_'+row.turn_id if final['evidence'] else None,
                                 tuple(action_view(a,row.payload.get('ticket_bindings',{}).get(a.action_id)) for a in saved))

    @database_errors
    def mark_terminal(self,turn,status,code=None):
        if status not in ('failed','interrupted'): raise ValueError('invalid terminal state')
        with self.database.sessions.begin() as session:
            row=self._turn(session,turn,None)
            if row.final_message_id is None and row.status=='active':
                row.status=status;row.payload={**row.payload,'error_code':code}

    @database_errors
    def interrupt_active(self,cid,user_id):
        with self.database.sessions.begin() as session:
            ChatRepository._owned(session,cid,user_id,lock=True)
            rows=session.scalars(select(WorkflowTurn).where(WorkflowTurn.conversation_id==cid,
                WorkflowTurn.status=='active',WorkflowTurn.final_message_id.is_(None)).with_for_update()).all()
            for row in rows:
                row.status='interrupted';row.payload={**row.payload,'error_code':'previous_run_incomplete'}

    @database_errors
    def list_actions(self,cid,user_id,message_id):
        with self.database.sessions() as session:
            ChatRepository._owned(session,cid,user_id)
            message=session.get(Message,message_id)
            if message is None or message.conversation_id!=cid or message.role!='assistant':
                raise ServiceError('workflow_message_not_found',404,'回复不存在。')
            actions=session.scalars(select(WorkflowAction).join(WorkflowTurn).where(
                WorkflowTurn.conversation_id==cid,WorkflowAction.origin_assistant_message_id==message_id)).all()
            return tuple(action_view(a,session.get(WorkflowTurn,a.turn_id).payload.get('ticket_bindings',{}).get(a.action_id)) for a in actions)

    @database_errors
    def load_citations(self,cid,user_id,evidence_id):
        with self.database.sessions() as session:
            ChatRepository._owned(session,cid,user_id)
            row=session.get(WorkflowTurn,evidence_id.removeprefix('wf_'))
            if row is None or row.conversation_id!=cid or row.final_message_id is None:
                raise ServiceError('citation_not_found',404,'未找到工作流引用。')
            try:
                final=row.payload['final']
                if digest(final)!=row.payload['final_hash']: raise ValueError('snapshot hash mismatch')
                citations=tuple(CitationRecord.model_validate(c) for c in final['evidence']['citations'])
                if not 1<=len(citations)<=10 or [c.number for c in citations]!=list(range(1,len(citations)+1)):
                    raise ValueError('invalid citations')
                return citations
            except (KeyError,TypeError,ValueError,ValidationError):
                raise ServiceError('citation_invalid',409,'工作流引用快照不完整，请核查。') from None

    def _action(self,session,cid,user_id,action_id,*,lock=False):
        ChatRepository._owned(session,cid,user_id,lock=lock)
        statement=select(WorkflowAction).join(WorkflowTurn).where(WorkflowAction.action_id==action_id,
            WorkflowTurn.conversation_id==cid,WorkflowAction.kind=='ticket')
        row=session.scalar(statement.with_for_update() if lock else statement)
        if row is None:raise ServiceError('workflow_action_not_found',404,'未找到该会话的工单建议。')
        return row

    @database_errors
    def read_action(self,cid,user_id,action_id):
        with self.database.sessions() as session:
            row=self._action(session,cid,user_id,action_id)
            return TicketActionResult(row.action_id,row.status,row.result)

    @database_errors
    def action_binding(self,cid,user_id,action_id):
        with self.database.sessions() as session:
            row=self._action(session,cid,user_id,action_id)
            return session.get(WorkflowTurn,row.turn_id).payload.get('ticket_bindings',{}).get(action_id)

    @database_errors
    def claim_action(self,cid,user_id,action_id,description,ticket_type,*,refund=None):
        request_hash=digest({'description':description,'ticket_type':ticket_type,**({'refund':refund} if refund else {})})
        with self.database.sessions.begin() as session:
            row=self._action(session,cid,user_id,action_id,lock=True)
            binding=session.get(WorkflowTurn,row.turn_id).payload.get('ticket_bindings',{}).get(action_id)
            if binding:
                from retailq.workflow.refunds import RefundRequest,refund_description
                if refund is None:raise ServiceError('refund_reason_required',409,'请从退款表单选择固定原因后提交。')
                validated=RefundRequest(user_id=user_id,reason=refund.get('reason'),request_key=refund.get('request_key'))
                if (refund.get('order_id')!=binding['order_id'] or ticket_type!='退款'
                        or description!=refund_description(binding['order_id'],validated.reason)):
                    raise ServiceError('refund_binding_conflict',409,'退款申请与绑定订单不一致。')
                from sqlalchemy import inspect
                column=next(c for c in inspect(session.connection()).get_columns('tickets') if c['name']=='ticket_type')
                if '退款' not in getattr(column['type'],'enums',()):raise ServiceError('router_schema_missing',503,'请先执行第六章显式退款枚举迁移。')
            elif ticket_type=='退款' or refund is not None:raise ServiceError('refund_action_required',409,'退款必须使用本单回复下的申请入口。')
            if row.request_hash is not None and row.request_hash!=request_hash:
                raise ServiceError('workflow_action_conflict',409,'该动作已确认其他内容，请先核查原工单。')
            is_new=row.status=='offered'
            if is_new:
                arguments={'description':description,'ticket_type':ticket_type}
                source=session.get(WorkflowTurn,row.turn_id,with_for_update=True)
                source.payload={**source.payload,'action_requests':{**source.payload.get('action_requests',{}),row.tool_call_id:arguments}}
                row.request_hash=request_hash;row.status='executing'
            return {**action_view(row),'tool_call_id':row.tool_call_id,'request_hash':row.request_hash,'is_new':is_new}

    @database_errors
    def settle_action(self,cid,user_id,action_id,outcome):
        with self.database.sessions.begin() as session:
            row=self._action(session,cid,user_id,action_id,lock=True)
            if row.status!='completed':
                row.status='completed' if outcome.payload['ok'] else 'unknown'
                row.result=outcome.payload.get('data') if outcome.payload['ok'] else None
            return TicketActionResult(row.action_id,row.status,row.result)

    @database_errors
    def reconcile_action(self,cid,user_id,action_id):
        with self.database.sessions.begin() as session:
            row=self._action(session,cid,user_id,action_id,lock=True)
            if row.status not in ('offered','completed'):
                from retailq.conversation_context.audit import action_receipt
                payload=action_receipt(session,row) or {}
                if payload.get('ok') is True:row.status='completed';row.result=payload['data']
                else:row.status='unknown'
            return TicketActionResult(row.action_id,row.status,row.result)
