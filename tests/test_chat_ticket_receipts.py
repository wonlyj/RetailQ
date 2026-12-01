import asyncio
from dataclasses import replace
import time

import pytest
from sqlalchemy import select,func

from retailq.config import Settings
from retailq.errors import ServiceError
from retailq.models import Ticket
from retailq.repositories import ChatRepository
from retailq.schemas import ChatRequest
from retailq.tools.catalog import schema_fingerprint
from retailq.tools.runtime import ToolContext,build_registry
from retailq.workflow.repository import WorkflowRepository


def prepared(db):
    from retailq.workflow.ticket_receipts import ChatTicketReceipts
    workflow=WorkflowRepository(db)
    turn=workflow.start_turn(ChatRequest(user_id='chat-ticket-owner',message='订单1001的杯子收到时破损，帮我建个售后工单'))
    context=ToolContext(turn.conversation_id,'chat-ticket-owner',turn_id=turn.turn_id,user_message_id=turn.user_message_id)
    registry=build_registry(ChatRepository(db),context,Settings(_env_file=None))
    definition=next(d for d in registry.snapshot.definitions if d.key.name=='create_ticket')
    call={'id':'chat-ticket-1','name':'create_ticket','args':{'description':'订单1001的杯子收到时破损','ticket_type':'售后'}}
    fingerprint=schema_fingerprint(definition)
    pending={'kind':'ticket_preview','conversation_id':turn.conversation_id,'turn_id':turn.turn_id,
        'interrupt_id':'preview-1','tool_call_id':call['id'],'arguments':call['args'],'definition_hash':fingerprint,
        'pause_budget':{'remaining_active_seconds':100}}
    workflow.save_pending(turn,context.user_id,pending,100)
    workflow.claim_resume(turn,context.user_id,'preview-1','a'*32,{'interrupt_id':'preview-1','confirm':True})
    receipts=ChatTicketReceipts(db)
    grant=receipts.confirm(turn,context.user_id,interrupt_id='preview-1',call=call,definition_hash=fingerprint,request_key='a'*32)
    return workflow,receipts,turn,registry,call,grant


@pytest.mark.mysql
def test_chat_confirmed_ticket_replays_original_after_commit_before_checkpoint(test_database):
    workflow,receipts,turn,registry,call,grant=prepared(test_database)
    first=receipts.create(registry.context,call,grant)
    from retailq.workflow.ticket_receipts import ChatTicketReceipts
    recovered=ChatTicketReceipts(test_database)
    assert recovered.load(turn,registry.context.user_id,call['id'])=={'ok':True,'data':first}
    assert recovered.create(registry.context,call,grant)==first
    assert first['ticket_no'].startswith('T')
    with test_database.sessions() as s:
        assert s.scalar(select(func.count()).select_from(Ticket).where(Ticket.conversation_id==turn.conversation_id))==1


@pytest.mark.mysql
def test_chat_ticket_fact_is_recovered_without_claiming_old_button_confirmation(test_database):
    from retailq.conversation_context.history import HistoryLoader,recover_messages
    from retailq.workflow.ticket_requests import request_messages,resolve_ticket_request
    workflow,receipts,turn,registry,call,grant=prepared(test_database)
    result=receipts.create(registry.context,call,grant)
    history=recover_messages(HistoryLoader(workflow,ChatRepository(test_database)).load(turn.conversation_id,registry.context.user_id))
    facts=[m for m in history if m.additional_kwargs.get('context_chat_ticket')]
    assert len(facts)==1 and result['ticket_no'] in facts[0].content
    assert '用户通过按钮确认' not in facts[0].content
    assert resolve_ticket_request(request_messages(history)) is None


@pytest.mark.mysql
def test_late_success_does_not_conflict_with_initial_timeout_envelope(test_database):
    from langchain_core.messages import AIMessage
    workflow,receipts,turn,registry,call,grant=prepared(test_database)
    workflow.record_tool_request(turn,AIMessage(content='',tool_calls=[call]))
    ticket=receipts.create(registry.context,call,grant)
    initial={'ok':False,'error':{'code':'outcome_unknown','message':'超时待核查'}}
    workflow.record_tool_result(turn,call['id'],initial)
    assert receipts.load(turn,registry.context.user_id,call['id'])['data']==ticket
    assert workflow.load_tool_outcome(turn,call['id'])==initial


@pytest.mark.mysql
@pytest.mark.parametrize('mutation',['user','description','definition','refund'])
def test_chat_write_rejects_forged_identity_or_changed_confirmation(test_database,mutation):
    workflow,receipts,turn,registry,call,grant=prepared(test_database)
    context=registry.context
    if mutation=='user':context=replace(context,user_id='other')
    elif mutation=='description':call={**call,'args':{**call['args'],'description':'模型编造的问题'}}
    elif mutation=='definition':grant=replace(grant,definition_hash='forged')
    else:call={**call,'args':{**call['args'],'ticket_type':'退款'}}
    with pytest.raises(ServiceError):receipts.create(context,call,grant)
    with test_database.sessions() as s:assert s.scalar(select(func.count()).select_from(Ticket).where(Ticket.conversation_id==turn.conversation_id))==0


@pytest.mark.mysql
@pytest.mark.anyio
async def test_chat_write_timeout_is_not_retried_and_late_receipt_is_visible(test_database,monkeypatch):
    workflow,receipts,turn,registry,call,grant=prepared(test_database)
    from retailq.workflow.ticket_receipts import ChatTicketReceipts
    original=ChatTicketReceipts.create;calls=[]
    def slow(self,*args):
        calls.append(1);time.sleep(.15);return original(self,*args)
    monkeypatch.setattr(ChatTicketReceipts,'create',slow)
    registry.settings=Settings(_env_file=None,tool_timeout_seconds=.05)
    result=await registry.execute(call,grant=grant)
    assert result.payload['error']['code']=='outcome_unknown'
    await registry.drain()
    assert calls==[1]
    assert receipts.load(turn,registry.context.user_id,call['id'])['ok']
    from retailq.tools.models import ToolAuditLog
    with test_database.sessions() as s:
        audit=s.scalar(select(ToolAuditLog).where(ToolAuditLog.tool_call_id==call['id']))
        assert audit.status=='超时' and audit.retry_count==0
