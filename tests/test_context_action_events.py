from sqlalchemy import select

from retailq.models import Conversation
from retailq.repositories import ChatRepository
from retailq.schemas import ChatRequest
from retailq.workflow.models import WorkflowTurn
from retailq.workflow.repository import WorkflowRepository


def test_late_action_fact_binds_once_to_new_user_turn_after_old_coverage(test_database):
    repository = WorkflowRepository(test_database)
    original = repository.start_turn(ChatRequest(user_id='event-owner',message='我要投诉物流'))
    final = repository.finalize(original,{'user_id':'event-owner','answer':'尚未建工单','status':'completed','actions':['ticket']})
    with test_database.sessions.begin() as session:
        session.get(Conversation,original.conversation_id).summary_upto_msg_id = final.message_id
    claim = repository.claim_action(original.conversation_id,'event-owner',final.actions[0]['action_id'],'查询延迟原因','投诉')
    result = ChatRepository(test_database).create_ticket(original.conversation_id,'event-owner','查询延迟原因','投诉',claim['tool_call_id'])
    first = repository.start_turn(ChatRequest(user_id='event-owner',conversation_id=original.conversation_id,message='工单建好了吗'))
    repository.finalize(first,{'user_id':'event-owner','answer':'已建工单','status':'completed','actions':[]})
    second = repository.start_turn(ChatRequest(user_id='event-owner',conversation_id=original.conversation_id,message='谢谢'))
    with test_database.sessions() as session:
        events = session.get(WorkflowTurn,first.turn_id).payload.get('action_events',[])
        assert len(events) == 1
        assert events[0]['bound_user_message_id'] == first.user_message_id
        assert events[0]['payload']['result']['ticket_no'] == result['ticket_no']
        assert session.get(WorkflowTurn,second.turn_id).payload.get('action_events',[]) == []
        assert session.get(Conversation,original.conversation_id).summary_upto_msg_id == final.message_id


def test_unknown_then_completed_action_produces_distinct_event_versions(test_database):
    from retailq.tools.runtime import failure
    repository = WorkflowRepository(test_database)
    turn = repository.start_turn(ChatRequest(user_id='event-owner',message='投诉'))
    final = repository.finalize(turn,{'user_id':'event-owner','answer':'请选择','status':'completed','actions':['ticket']})
    aid = final.actions[0]['action_id']
    claim = repository.claim_action(turn.conversation_id,'event-owner',aid,'配送延迟','投诉')
    repository.settle_action(turn.conversation_id,'event-owner',aid,failure('outcome_unknown','待核查'))
    first = repository.start_turn(ChatRequest(user_id='event-owner',conversation_id=turn.conversation_id,message='进展呢'))
    ChatRepository(test_database).create_ticket(turn.conversation_id,'event-owner','配送延迟','投诉',claim['tool_call_id'])
    repository.reconcile_action(turn.conversation_id,'event-owner',aid)
    second = repository.start_turn(ChatRequest(user_id='event-owner',conversation_id=turn.conversation_id,message='现在呢'))
    with test_database.sessions() as session:
        before = session.get(WorkflowTurn,first.turn_id).payload['action_events'][0]
        after = session.get(WorkflowTurn,second.turn_id).payload['action_events'][0]
        assert before['payload']['status'] == 'unknown'
        assert after['payload']['status'] == 'completed'
        assert before['event_id'] != after['event_id']
