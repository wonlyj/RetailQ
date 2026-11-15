from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

import pytest
from sqlalchemy import select

from retailq.errors import ServiceError
from retailq.models import Conversation, Message
from retailq.workflow.models import WorkflowTurn


def completed_history(database):
    with database.sessions.begin() as session:
        row = Conversation(user_id='context-owner')
        session.add(row); session.flush()
        cid = row.id
        ids = []
        for n in range(5):
            user = Message(conversation_id=cid,role='user',content=f'订单1001轮次{n}')
            session.add(user);session.flush()
            answer = Message(conversation_id=cid,role='assistant',content=f'原始答复{n}')
            session.add(answer);session.flush()
            ids.extend([user.id,answer.id])
            session.add(WorkflowTurn(turn_id=f'{cid:016x}{n:016x}',conversation_id=cid,user_message_id=user.id,
                final_message_id=answer.id,status='completed',payload={}))
        return cid, ids


def make_batch(cid, ids, **kwargs):
    from retailq.conversation_context.contracts import SummaryBatch
    return SummaryBatch(batch_id='synthetic-batch',conversation_id=cid,user_id='context-owner',
        expected_summary_upto_msg_id=None,from_msg_id=ids[0],upto_msg_id=ids[5],
        captured_layer1_from_msg_id=ids[6],messages=(),prior_summaries=(),input_tokens_estimate=200,**kwargs)


def test_boundary_cas_and_append_leave_original_messages_intact(test_database):
    from retailq.conversation_context.repository import ContextRepository
    from retailq.conversation_context.contracts import SummaryResult
    cid, ids = completed_history(test_database)
    repository = ContextRepository(test_database)
    with test_database.sessions() as session:
        before = [(m.id,m.content) for m in session.scalars(select(Message).where(Message.conversation_id==cid)).all()]
    assert repository.advance_layer1(cid,'context-owner',expected_from=None,new_from=ids[6])
    assert not repository.advance_layer1(cid,'context-owner',expected_from=None,new_from=ids[8])
    batch = make_batch(cid,ids)
    segment = repository.append_summary(batch,SummaryResult('用户询问订单1001物流，尚待解决。',200,30))
    assert segment.segment_no == 1 and segment.upto_msg_id == ids[5]
    assert repository.append_summary(batch,SummaryResult('重复摘要',200,10)) is None
    snapshot = repository.load_snapshot(cid,'context-owner')
    assert snapshot.summary_upto_msg_id == ids[5] and snapshot.layer1_from_msg_id == ids[6]
    with test_database.sessions() as session:
        assert [(m.id,m.content) for m in session.scalars(select(Message).where(Message.conversation_id==cid)).all()] == before
    with pytest.raises(ServiceError): repository.load_snapshot(cid,'CONTEXT-OWNER')


def test_boundary_rejects_backwards_foreign_and_assistant_ids(test_database):
    from retailq.conversation_context.repository import ContextRepository
    cid, ids = completed_history(test_database)
    repository = ContextRepository(test_database)
    assert repository.advance_layer1(cid,'context-owner',expected_from=None,new_from=ids[6])
    for invalid in (ids[4],ids[7],1):
        with pytest.raises(ServiceError):
            repository.advance_layer1(cid,'context-owner',expected_from=ids[6],new_from=invalid)


def test_duplicate_workers_append_at_most_one_segment(test_database):
    from retailq.conversation_context.repository import ContextRepository
    from retailq.conversation_context.contracts import SummaryResult
    cid, ids = completed_history(test_database)
    repository = ContextRepository(test_database)
    repository.advance_layer1(cid,'context-owner',expected_from=None,new_from=ids[6])
    batch = make_batch(cid,ids)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: repository.append_summary(batch,SummaryResult('合成事实',100,10)),range(2)))
    assert sum(result is not None for result in results) == 1
    assert len(repository.load_snapshot(cid,'context-owner').summaries) == 1


def test_summary_rejects_cut_turn_and_accepts_later_layer1_advance(test_database):
    from retailq.conversation_context.repository import ContextRepository
    from retailq.conversation_context.contracts import SummaryResult
    cid, ids = completed_history(test_database)
    repository = ContextRepository(test_database)
    repository.advance_layer1(cid,'context-owner',expected_from=None,new_from=ids[6])
    batch = make_batch(cid,ids)
    with pytest.raises(ServiceError):
        repository.append_summary(replace(batch,upto_msg_id=ids[4]),SummaryResult('不完整',10,10))
    repository.advance_layer1(cid,'context-owner',expected_from=ids[6],new_from=ids[8])
    assert repository.append_summary(batch,SummaryResult('',200,0)).segment_no == 1
    assert repository.load_snapshot(cid,'context-owner').layer1_from_msg_id == ids[8]
