from concurrent.futures import ThreadPoolExecutor
import json

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from retailq.app import create_app
from retailq.config import Settings
from retailq.models import Message
from retailq.schemas import ChatRequest
from retailq.workflow.repository import WorkflowRepository


OWNER = 'chapter-nine-feedback-owner'
pytestmark = pytest.mark.mysql


@pytest.fixture
def feedback_client(test_database):
    settings = Settings(
        mysql_port=3307, mysql_database='retailq_test',
        flywheel_enabled=True, openai_api_key='', knowledge_enabled=False,
    )
    with TestClient(create_app(settings)) as client:
        yield client


def persist_turn(database, question, *, cid=None, route='knowledge', snapshot='legacy', gate=None):
    repository = WorkflowRepository(database)
    turn = repository.start_turn(ChatRequest(message=question, user_id=OWNER, conversation_id=cid))
    state = {'user_id': OWNER, 'answer': '已完成的客服答复。', 'status': 'completed', 'actions': [],
             'route': route, 'gate': gate, 'evidence': {}}
    if snapshot != 'legacy':
        state['retrieved_chunks'] = snapshot
    return turn, repository.finalize(turn, state)


def post_feedback(client, cid, mid, *, user_id=OWNER):
    return client.post(f'/api/conversations/{cid}/messages/{mid}/feedback',
                       json={'user_id': user_id, 'value': 'down'})


def pool_row(database, pool_id):
    with database.engine.connect() as connection:
        row = connection.execute(text(
            'SELECT raw_question, source, retrieved_chunks, retrieved_chunks IS NULL'
            ' FROM low_confidence_questions WHERE id=:id'
        ), {'id': pool_id}).one()
        return row[0], row[1], json.loads(row[2]) if row[2] is not None else None, row[3]


def test_downvote_uses_older_turn_snapshot_after_index_change(test_database, feedback_client):
    old = [{'chunk_id': 7, 'rank': 1, 'score': 0.18, 'question': '旧规则',
            'text': '此片段属于较早的一轮。', 'source': 'policies/old.md'}]
    turn, final = persist_turn(test_database, '第一次问什么？', snapshot=old)
    persist_turn(test_database, '第二次问什么？', cid=turn.conversation_id, snapshot=[
        {**old[0], 'score': 0.92, 'text': '新索引中的另一段。'},
    ])

    response = post_feedback(feedback_client, turn.conversation_id, final.message_id)

    assert response.status_code == 200, response.text
    assert pool_row(test_database, response.json()['pool_id']) == ('第一次问什么？', 'user_feedback', old, 0)


def test_downvote_idempotent_and_owner_bound(test_database, feedback_client):
    turn, final = persist_turn(test_database, '对应答复是哪条？', snapshot=[])
    cid, mid = turn.conversation_id, final.message_id
    assert post_feedback(feedback_client, cid, mid, user_id=OWNER.upper()).status_code == 404
    assert post_feedback(feedback_client, cid, turn.user_message_id).status_code == 404
    ongoing = WorkflowRepository(test_database).start_turn(
        ChatRequest(message='未完成的另一轮', user_id=OWNER, conversation_id=cid)
    )
    with test_database.sessions.begin() as session:
        draft = Message(conversation_id=cid, role='assistant', content='只有工具调用的中间步骤',
                        tool_calls=[{'id': 'incomplete-workflow'}])
        session.add(draft)
        session.flush()
        draft_id = draft.id
    assert post_feedback(feedback_client, cid, ongoing.user_message_id).status_code == 404
    assert post_feedback(feedback_client, cid, draft_id).status_code == 404
    with ThreadPoolExecutor(max_workers=2) as executor:
        results = tuple(executor.map(lambda _: post_feedback(feedback_client, cid, mid), range(2)))
    assert [result.status_code for result in results] == [200, 200]
    assert results[0].json() == results[1].json()
    with test_database.engine.connect() as connection:
        assert connection.scalar(text("SELECT count(*) FROM low_confidence_questions WHERE source='user_feedback'")) == 1


@pytest.mark.parametrize(('route', 'snapshot', 'expected', 'is_sql_null'), [
    ('smalltalk', None, None, 1),
    ('knowledge', [], [], 0),
    ('knowledge', 'legacy', {'status': 'unavailable', 'chunks': []}, 0),
])
def test_separates_no_retrieval_empty_and_legacy_unknown(
    test_database, feedback_client, route, snapshot, expected, is_sql_null,
):
    turn, final = persist_turn(test_database, '本轮用户原文', route=route, snapshot=snapshot)
    response = post_feedback(feedback_client, turn.conversation_id, final.message_id)
    assert response.status_code == 200, response.text
    assert pool_row(test_database, response.json()['pool_id']) == (
        '本轮用户原文', 'user_feedback', expected, is_sql_null,
    )


def test_feedback_recovers_legacy_faq_only_from_bound_tool_receipt(test_database, feedback_client):
    from retailq.repositories import ChatRepository

    repository = ChatRepository(test_database)
    cid = repository.start_turn(OWNER, None, [], '先前的知识问题')
    repository.append_message(cid, OWNER, 'assistant', None, [
        {'id': 'faq-bound', 'function': {'name': 'query_faq'}},
    ])
    tool_id = repository.append_message(cid, OWNER, 'tool', '{}', None, 'faq-bound')
    mid = repository.append_message(cid, OWNER, 'assistant', '早期回答')
    with test_database.sessions.begin() as session:
        session.get(Message, tool_id).content = json.dumps({
            'rag_finalization': {'assistant_message_id': mid},
            'rag_evidence': {'citations': [{'chunk_id': 7, 'relevance_rank': 1,
                                           'questions': '要核对什么？', 'text': '早期正文', 'source_key': 'review'}]},
        })
    repository.start_turn(OWNER, cid, [], '后来问了另一件事')

    response = post_feedback(feedback_client, cid, mid)

    assert response.status_code == 200, response.text
    assert pool_row(test_database, response.json()['pool_id']) == (
        '先前的知识问题', 'user_feedback', {'status': 'partial', 'chunks': [
            {'chunk_id': 7, 'rank': 1, 'score': None, 'question': '要核对什么？',
             'text': '早期正文', 'source': 'review'},
        ]}, 0,
    )


def test_retrieval_rejection_keeps_original_candidates(test_database):
    chunks = [{'chunk_id': 3, 'rank': 1, 'score': 0.02, 'question': '不相关问题',
               'text': '实际召回的弱候选', 'source': 'review'}]
    turn, _ = persist_turn(test_database, '未知问题', snapshot=chunks, gate={'allowed': False})
    with test_database.engine.connect() as connection:
        pool_id = connection.scalar(text(
            'SELECT id FROM low_confidence_questions WHERE conversation_id=:cid'
        ), {'cid': turn.conversation_id})
    assert pool_row(test_database, pool_id) == ('未知问题', 'retrieval_low_conf', chunks, 0)
