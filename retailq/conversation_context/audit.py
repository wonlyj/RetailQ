"""Durable tool envelopes and versioned user-action facts, outside messages."""
from dataclasses import asdict
from datetime import datetime
from hashlib import sha256
import json
import secrets

from sqlalchemy import select
from langchain_core.messages import AIMessage

from retailq.conversation_context.contracts import ActionReceiptEvent
from retailq.errors import ServiceError
from retailq.models import Message, Ticket
from retailq.repositories import ChatRepository, database_errors
from retailq.workflow.models import WorkflowAction, WorkflowTurn


def action_receipt(session, action):
    source = session.get(WorkflowTurn, action.turn_id)
    value = source.payload.get('action_tool_results', {}).get(action.tool_call_id)
    if value is not None:
        return value
    legacy = session.scalar(select(Message).where(Message.conversation_id==source.conversation_id,
        Message.role=='tool', Message.tool_call_id.collate('utf8mb4_0900_bin')==action.tool_call_id))
    if legacy is not None:
        return json.loads(legacy.content)
    if action.status=='completed' and action.result is not None:
        return {'ok':True, 'data':action.result}
    return None


def action_fact(session, action):
    source = session.get(WorkflowTurn,action.turn_id)
    arguments = source.payload.get('action_requests',{}).get(action.tool_call_id)
    if arguments is None and action.request_message_id is not None:
        old = session.get(Message,action.request_message_id)
        arguments = json.loads(old.tool_calls[0]['function']['arguments']) if old else {}
    receipt = action_receipt(session,action) or {}
    result = receipt.get('data') if receipt.get('ok') is True else action.result if action.status=='completed' else None
    text = '工单工具已确认：'+json.dumps(result,ensure_ascii=False) if result else '工单创建结果尚未确认，请核查后再操作。'
    return AIMessage(content=f'用户通过按钮确认建工单（原回复{action.origin_assistant_message_id}，动作{action.action_id}）。确认内容：{json.dumps(arguments or {},ensure_ascii=False)}。{text}')


class ReceiptAudit:
    def __init__(self, database):
        self.database = database

    @database_errors
    def load(self, cid, user_id, call_id):
        with self.database.sessions() as session:
            ChatRepository._owned(session,cid,user_id)
            return self.load_in_session(session,cid,call_id)

    @staticmethod
    def load_in_session(session,cid,call_id):
        turns = session.scalars(select(WorkflowTurn).where(WorkflowTurn.conversation_id==cid)).all()
        for turn in turns:
            for key in ('chat_tool_results','tool_results','action_tool_results'):
                if call_id in turn.payload.get(key,{}):
                    return turn.payload[key][call_id]
        legacy = session.scalar(select(Message).where(Message.conversation_id==cid,Message.role=='tool',
            Message.tool_call_id.collate('utf8mb4_0900_bin')==call_id))
        return json.loads(legacy.content) if legacy is not None else None

    @database_errors
    def create_ticket(self,cid,user_id,action_id,description,ticket_type,call_id):
        with self.database.sessions.begin() as session:
            ChatRepository._owned(session,cid,user_id,lock=True)
            action = session.scalar(select(WorkflowAction).join(WorkflowTurn).where(WorkflowAction.action_id==action_id,
                WorkflowTurn.conversation_id==cid,WorkflowAction.tool_call_id==call_id).with_for_update())
            if action is None or action.kind!='ticket' or action.status=='offered':
                raise ServiceError('missing_tool_request',409,'缺少用户已确认的工单申请。')
            source = session.get(WorkflowTurn,action.turn_id,with_for_update=True)
            args = source.payload.get('action_requests',{}).get(call_id)
            if args is None and action.request_message_id is not None:
                old = session.get(Message,action.request_message_id)
                args = json.loads(old.tool_calls[0]['function']['arguments']) if old else None
            if args != {'description':description,'ticket_type':ticket_type}:
                raise ServiceError('workflow_action_conflict',409,'工单参数与已确认请求不一致。')
            existing = action_receipt(session,action)
            if existing is not None:
                if existing.get('ok') is True:
                    return existing['data']
                raise ServiceError('tool_call_already_resolved',409,'该工具申请已有失败回执，请核查后再操作。')
            number = 'T'+datetime.now().strftime('%Y%m%d')+secrets.token_hex(8).upper()
            result = {'ticket_no':number,'ticket_type':ticket_type,'status':'待处理'}
            session.add(Ticket(ticket_no=number,conversation_id=cid,description=description,ticket_type=ticket_type))
            receipts = {**source.payload.get('action_tool_results',{}),call_id:{'ok':True,'data':result}}
            source.payload = {**source.payload,'action_tool_results':receipts}
            action.status='completed';action.result=result
            return result

    @database_errors
    def record_failure(self,cid,user_id,call_id,payload):
        with self.database.sessions.begin() as session:
            ChatRepository._owned(session,cid,user_id,lock=True)
            action = session.scalar(select(WorkflowAction).join(WorkflowTurn).where(WorkflowTurn.conversation_id==cid,
                WorkflowAction.tool_call_id==call_id).with_for_update())
            if action is None:
                raise ServiceError('missing_tool_request',409,'未找到已确认的动作。')
            prior = action_receipt(session,action)
            if prior and prior.get('ok') is True:
                return
            source = session.get(WorkflowTurn,action.turn_id,with_for_update=True)
            source.payload={**source.payload,'action_tool_results':{**source.payload.get('action_tool_results',{}),call_id:payload}}
            if action.status!='completed':
                action.status='unknown'

    def bind_late_events(self,session,*,cid,user_id,target_turn_id,target_user_message_id):
        # Caller owns the conversation row lock. All action mutations use it too.
        turns = session.scalars(select(WorkflowTurn).where(WorkflowTurn.conversation_id==cid)).all()
        seen = {event['event_id'] for turn in turns for event in turn.payload.get('action_events',[])}
        actions = session.scalars(select(WorkflowAction).join(WorkflowTurn).where(WorkflowTurn.conversation_id==cid,
            WorkflowAction.kind=='ticket',WorkflowAction.status!='offered').order_by(WorkflowAction.updated_at,WorkflowAction.action_id)).all()
        events = []
        for action in actions:
            receipt = action_receipt(session,action)
            status = 'completed' if receipt and receipt.get('ok') is True else action.status
            result = receipt['data'] if status=='completed' and receipt else action.result
            source = session.get(WorkflowTurn,action.turn_id)
            data = {'status':status,'result':result,'origin_assistant_message_id':action.origin_assistant_message_id,
                    'request':source.payload.get('action_requests',{}).get(action.tool_call_id,{})}
            event_id = action.action_id+':'+sha256(json.dumps(data,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode('utf-8')).hexdigest()
            if event_id not in seen:
                events.append(ActionReceiptEvent(event_id,action.action_id,action.updated_at.isoformat(),data,target_user_message_id))
                seen.add(event_id)
        target = session.get(WorkflowTurn,target_turn_id)
        target.payload={**target.payload,'action_events':[asdict(event) for event in events]}
        return tuple(events)
