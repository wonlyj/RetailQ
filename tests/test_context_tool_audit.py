import pytest
from langchain_core.messages import AIMessage
from sqlalchemy import func, select

from retailq.errors import ServiceError
from retailq.models import Message, Ticket
from retailq.repositories import ChatRepository
from retailq.schemas import ChatRequest
from retailq.workflow.repository import WorkflowRepository


def test_new_read_tool_receipts_are_durable_without_message_rows(test_database):
    repository = WorkflowRepository(test_database)
    turn = repository.start_turn(ChatRequest(user_id='audit-owner',message='订单1001'))
    selection = AIMessage('',tool_calls=[{'id':'synthetic-call','name':'query_order','args':{'order_id':'1001'}}])
    repository.record_tool_request(turn,selection)
    payload = {'ok':True,'data':{'order_id':'1001','source':'demo'}}
    repository.record_tool_result(turn,'synthetic-call',payload)
    assert repository.load_tool_outcome(turn,'synthetic-call') == payload
    with test_database.sessions() as session:
        rows = session.scalars(select(Message).where(Message.conversation_id==turn.conversation_id)).all()
        assert [(r.role,r.content) for r in rows] == [('user','订单1001')]
    with pytest.raises(ServiceError):
        repository.record_tool_result(turn,'synthetic-call',{'ok':False})


def test_ticket_commit_has_durable_receipt_before_action_settlement(test_database):
    from retailq.conversation_context.audit import ReceiptAudit
    repository = WorkflowRepository(test_database)
    turn = repository.start_turn(ChatRequest(user_id='audit-owner',message='我要投诉'))
    final = repository.finalize(turn,{'user_id':'audit-owner','answer':'请选择','status':'completed','actions':['ticket']})
    action_id = final.actions[0]['action_id']
    claim = repository.claim_action(turn.conversation_id,'audit-owner',action_id,'配送延迟','投诉')
    chat = ChatRepository(test_database)
    result = chat.create_ticket(turn.conversation_id,'audit-owner','配送延迟','投诉',claim['tool_call_id'])
    # Simulate losing the caller before settle_action: a fresh repository must recover.
    fresh = WorkflowRepository(test_database)
    assert fresh.reconcile_action(turn.conversation_id,'audit-owner',action_id).ticket == result
    assert chat.create_ticket(turn.conversation_id,'audit-owner','配送延迟','投诉',claim['tool_call_id']) == result
    assert ReceiptAudit(test_database).load(turn.conversation_id,'audit-owner',claim['tool_call_id']) == {'ok':True,'data':result}
    with test_database.sessions() as session:
        rows = session.scalars(select(Message).where(Message.conversation_id==turn.conversation_id)).all()
        assert [r.role for r in rows] == ['user','assistant']
        assert session.scalar(select(func.count()).select_from(Ticket).where(Ticket.conversation_id==turn.conversation_id)) == 1


def test_new_receipt_loader_keeps_old_tool_rows_readable(test_database):
    from retailq.conversation_context.audit import ReceiptAudit
    assert ReceiptAudit(test_database).load(1,'seed-demo-user','seed-call') is None
    with test_database.sessions.begin() as session:
        session.add(Message(conversation_id=1,role='tool',tool_call_id='legacy-read-only',content='{"ok":true,"data":{"synthetic":true}}'))
    assert ReceiptAudit(test_database).load(1,'seed-demo-user','legacy-read-only')['data']['synthetic'] is True


def test_failure_receipt_never_overwrites_committed_ticket_success(test_database):
    repository = WorkflowRepository(test_database)
    turn = repository.start_turn(ChatRequest(user_id='audit-owner',message='投诉'))
    final = repository.finalize(turn,{'user_id':'audit-owner','answer':'请选择','status':'completed','actions':['ticket']})
    claim = repository.claim_action(turn.conversation_id,'audit-owner',final.actions[0]['action_id'],'配送延迟','投诉')
    chat = ChatRepository(test_database)
    result = chat.create_ticket(turn.conversation_id,'audit-owner','配送延迟','投诉',claim['tool_call_id'])
    chat.record_tool_failure(turn.conversation_id,'audit-owner',claim['tool_call_id'],{'ok':False,'error':{'code':'late'}})
    assert repository.reconcile_action(turn.conversation_id,'audit-owner',claim['action_id']).ticket == result


def test_agent_call_cannot_reuse_a_user_action_call_id(test_database):
    repository = WorkflowRepository(test_database)
    turn = repository.start_turn(ChatRequest(user_id='audit-owner',message='投诉'))
    final = repository.finalize(turn,{'user_id':'audit-owner','answer':'请选择','status':'completed','actions':['ticket']})
    claim = repository.claim_action(turn.conversation_id,'audit-owner',final.actions[0]['action_id'],'配送延迟','投诉')
    next_turn = repository.start_turn(ChatRequest(user_id='audit-owner',conversation_id=turn.conversation_id,message='订单1001'))
    reused = AIMessage('',tool_calls=[{'id':claim['tool_call_id'],'name':'query_order','args':{'order_id':'1001'}}])
    with pytest.raises(ServiceError) as exc:
        repository.record_tool_request(next_turn,reused)
    assert exc.value.code == 'reused_tool_call_id'
