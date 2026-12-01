"""Chat preview confirmations and ticket writes share durable transaction identity."""
from dataclasses import asdict
from datetime import datetime
import secrets

from sqlalchemy import select
from retailq.errors import ServiceError
from retailq.models import Message,Ticket
from retailq.repositories import ChatRepository,database_errors
from retailq.tools.contracts import ConfirmationGrant
from retailq.tools.permissions import arguments_hash
from retailq.workflow.contracts import TurnRef
from retailq.workflow.models import WorkflowTurn
from retailq.workflow.repository import WorkflowRepository
from retailq.workflow.ticket_requests import resolve_ticket_request


def denied():return ServiceError('permission_denied',409,'工单确认与当前请求不一致，未执行操作。')


def resume_claim(payload,interrupt_id):
    return payload.get('resume_claims',{}).get(interrupt_id) or payload.get('resume_claim',{})


def committed_ticket(payload, interrupt_id, *, request_key=None, selection=None):
    claim = resume_claim(payload, interrupt_id)
    if claim.get('interrupt_id') != interrupt_id or claim.get('selection', {}).get('confirm') is not True:
        return None
    if request_key is not None and (claim.get('request_key') != request_key or claim['selection'] != selection):
        return None
    for call_id, grant in payload.get('chat_confirmations', {}).items():
        if grant.get('interrupt_id') == interrupt_id:
            result = payload.get('chat_tool_results', {}).get(call_id, {})
            if result.get('ok'):
                return result['data']['ticket_no']
    return None


class ChatTicketReceipts:
    def __init__(self,database):self.database=database

    @staticmethod
    def evidence_in_session(session,row):
        boundary=0
        for prior in session.scalars(select(WorkflowTurn).where(WorkflowTurn.conversation_id==row.conversation_id,
                WorkflowTurn.user_message_id<row.user_message_id)).all():
            results=prior.payload.get('chat_tool_results',{})
            if any(value.get('ok') for value in results.values()):boundary=max(boundary,prior.user_message_id)
            pending=prior.payload.get('pending',{})
            claim=resume_claim(prior.payload,pending.get('interrupt_id'))
            if pending.get('kind')=='ticket_preview' and claim.get('selection',{}).get('cancel'):
                boundary=max(boundary,prior.user_message_id)
        messages=session.scalars(select(Message).where(Message.conversation_id==row.conversation_id,
            Message.role=='user',Message.id>boundary,Message.id<=row.user_message_id).order_by(Message.id)).all()
        return resolve_ticket_request(tuple({'id':m.id,'content':m.content or ''} for m in messages))

    @database_errors
    def confirm(self,turn: TurnRef,user_id,*,interrupt_id,call,definition_hash,request_key):
        with self.database.sessions.begin() as session:
            row=WorkflowRepository(self.database)._turn(session,turn,user_id)
            pending=row.payload.get('pending',{});claim=resume_claim(row.payload,interrupt_id)
            if (pending.get('kind')!='ticket_preview' or pending.get('interrupt_id')!=interrupt_id
                    or pending.get('tool_call_id')!=call['id'] or pending.get('arguments')!=call['args']
                    or pending.get('definition_hash')!=definition_hash or call['name']!='create_ticket'
                    or claim.get('interrupt_id')!=interrupt_id or claim.get('request_key')!=request_key
                    or claim.get('selection',{}).get('confirm') is not True or claim.get('selection',{}).get('cancel')):
                raise denied()
            evidence=self.evidence_in_session(session,row)
            if (evidence is None or not evidence.description or evidence.description!=call['args'].get('description')
                    or evidence.ticket_type!=call['args'].get('ticket_type')
                    or evidence.ticket_type not in ('售后','投诉','咨询')):raise denied()
            grant=ConfirmationGrant('chat',turn.conversation_id,user_id,turn.turn_id,call['id'],
                arguments_hash(call['args']),definition_hash,interrupt_id)
            confirmations={**row.payload.get('chat_confirmations',{})}
            previous=confirmations.get(call['id'])
            if previous is not None and previous!=asdict(grant):raise denied()
            confirmations[call['id']]=asdict(grant)
            row.payload={**row.payload,'chat_confirmations':confirmations}
            return grant

    def _verified_row(self,session,context,call,grant,*,lock=False):
        if not isinstance(grant,ConfirmationGrant) or grant.source!='chat':raise denied()
        ChatRepository._owned(session,context.conversation_id,context.user_id,lock=lock)
        row=session.get(WorkflowTurn,grant.turn_id,with_for_update=lock)
        if (row is None or row.conversation_id!=context.conversation_id or grant.user_id!=context.user_id
                or grant.conversation_id!=context.conversation_id or grant.turn_id!=context.turn_id
                or grant.tool_call_id!=call['id'] or call['name']!='create_ticket'
                or grant.arguments_hash!=arguments_hash(call['args'])
                or call['args'].get('ticket_type') not in ('售后','投诉','咨询')
                or row.payload.get('chat_confirmations',{}).get(call['id'])!=asdict(grant)):
            raise denied()
        return row

    @database_errors
    def verify(self,context,call,grant):
        with self.database.sessions() as session:
            self._verified_row(session,context,call,grant)
            return True

    @database_errors
    def create(self,context,call,grant):
        with self.database.sessions.begin() as session:
            row=self._verified_row(session,context,call,grant,lock=True)
            previous=row.payload.get('chat_tool_results',{}).get(call['id'])
            if previous is not None:
                if previous.get('ok'):return previous['data']
                raise ServiceError('tool_call_already_resolved',409,'该请求已有失败回执，请先核查。')
            result={'ticket_no':'T'+datetime.now().strftime('%Y%m%d')+secrets.token_hex(8).upper(),
                    'ticket_type':call['args']['ticket_type'],'status':'待处理'}
            session.add(Ticket(ticket_no=result['ticket_no'],conversation_id=context.conversation_id,
                description=call['args']['description'],ticket_type=call['args']['ticket_type']))
            row.payload={**row.payload,'chat_tool_results':{**row.payload.get('chat_tool_results',{}),call['id']:{'ok':True,'data':result}}}
            return result

    @database_errors
    def load(self,turn,user_id,call_id):
        with self.database.sessions() as session:
            row=WorkflowRepository(self.database)._turn(session,turn,user_id,lock=False)
            return row.payload.get('chat_tool_results',{}).get(call_id)

    @database_errors
    def record_failure(self,context,call_id,payload):
        with self.database.sessions.begin() as session:
            ChatRepository._owned(session,context.conversation_id,context.user_id,lock=True)
            row=session.get(WorkflowTurn,context.turn_id,with_for_update=True)
            if row is None or row.conversation_id!=context.conversation_id:raise denied()
            prior=row.payload.get('chat_tool_results',{}).get(call_id)
            if prior is None:
                row.payload={**row.payload,'chat_tool_results':{**row.payload.get('chat_tool_results',{}),call_id:payload}}
