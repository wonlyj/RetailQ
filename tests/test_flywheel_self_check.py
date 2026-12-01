from dataclasses import replace
import json

from fastapi import Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import select

from retailq.app import create_app
from retailq.flywheel.confidence import confidence_runtime_identity
from retailq.knowledge.rag_models import LowConfidenceQuestion
from tests.support.database import chat_settings
from tests.support.servers import run_server
from tests.support.workflow_upstream import WorkflowUpstream
from tests.test_chat_api import parse_sse
from tests.test_rag_answer import retrieval


pytestmark = pytest.mark.mysql


class KnowledgeUpstream(WorkflowUpstream):
    def __init__(self, decision):
        self.decision = decision
        self.knowledge_requests = []
        super().__init__('zero')
        self.intent = '商品咨询'
        self.answer_chunks = ['旧的直接作答[1]。']

    async def complete(self, request: Request):
        body = await request.json()
        if 'useful' not in body['messages'][0].get('content', ''):
            return await super().complete(request)
        self.knowledge_requests.append(body)
        return JSONResponse({
            'id': 'knowledge', 'object': 'chat.completion', 'model': 'test',
            'choices': [{'index': 0, 'message': {
                'role': 'assistant', 'content': json.dumps(self.decision, ensure_ascii=False),
            }, 'finish_reason': 'stop'}],
            'usage': {'prompt_tokens': 51, 'completion_tokens': 17, 'total_tokens': 68},
        })


@pytest.fixture
def submit_knowledge(tmp_path):
    def submit(decision):
        peer = KnowledgeUpstream(decision)
        with run_server(peer.app) as url:
            policy = tmp_path / 'policy.json'
            settings = chat_settings(url, workflow_checkpoint_path=str(tmp_path / 'graph.sqlite'),
                                     flywheel_enabled=True, flywheel_confidence_path=str(policy))
            result = retrieval(1)
            result.snapshot.identity_hash = 'demo-vector-identity'
            result.snapshot.fingerprints = ((1, 'demo-fingerprint'),)
            result.snapshot.retired_ids = ()
            result.candidates = (replace(result.candidates[0], score=0.8),)
            policy.write_text(json.dumps({
                'version': 1, 'identity': confidence_runtime_identity(settings, result.snapshot), 'fit_digest': 'a' * 64,
                'top1_scale': [0, 1], 'margin_scale': [0, 1], 'evidence_floor': 0.5,
                'weights': [5, 3, 2], 'threshold': 0.01,
            }), encoding='utf-8')
            with TestClient(create_app(settings)) as client:
                runtime = client.app.state.chat_service.runtime
                runtime.chat_repository.rag_retrieve = lambda question, **kwargs: result
                response = client.post('/api/chat/stream', json={
                    'user_id': 'chapter-nine-self-check', 'message': '这个型号能在室外使用吗？',
                })
                return parse_sse(response.text), peer.knowledge_requests
    return submit


def test_generation_abstention_falls_back_and_persists_original_evidence(test_database, submit_knowledge):
    events, requests = submit_knowledge({'useful': False, 'answer': '', 'reason': '证据没有室外使用条件', 'citations': []})
    assert len(requests) == 1
    assert [event[1]['text'] for event in events if event[0] == 'token'] == [
        '知识库中的信息不足以回答这个问题，请查看官方规则或联系人工客服。',
    ]
    assert events[-1][0] == 'done'
    assert not any(kind == 'sources' for kind, _ in events)
    with test_database.sessions() as session:
        pool = session.scalar(select(LowConfidenceQuestion))
        assert pool.source == 'self_check'
        assert pool.raw_question == '这个型号能在室外使用吗？'
        assert pool.reason == '证据没有室外使用条件'
        assert pool.retrieved_chunks[0]['score'] == 0.8
        assert '未满99元' in pool.retrieved_chunks[0]['text']


def test_invalid_structured_answer_does_not_masquerade_as_abstention(test_database, submit_knowledge):
    events, requests = submit_knowledge({'useful': False, 'answer': '不应流出中间答复', 'reason': '', 'citations': []})
    assert len(requests) == 1
    assert events[-1][0] == 'error'
    assert events[-1][1]['code'] == 'rag_answer_invalid'
    assert not any(kind == 'token' for kind, _ in events)
    with test_database.sessions() as session:
        assert session.scalar(select(LowConfidenceQuestion)) is None


def test_supported_structured_answer_keeps_citations_and_real_usage(test_database, submit_knowledge):
    from retailq.workflow.models import WorkflowTurn

    events, requests = submit_knowledge({'useful': True, 'answer': '规则见[1]。', 'reason': '', 'citations': [1]})
    assert [event[1]['text'] for event in events if event[0] == 'token'] == ['规则见[1]。']
    assert len(requests) == 1
    assert events[-1][0] == 'done'
    assert next(data for kind, data in events if kind == 'sources')['citations'][0]['chunk_id'] == '1'
    with test_database.sessions() as session:
        turn = session.scalar(select(WorkflowTurn))
        charge = turn.payload['usage']['entries'][-1]
        assert (charge['stage'], charge['input_tokens'], charge['output_tokens'], charge['source']) == (
            'knowledge_answer', 51, 17, 'provider',
        )
        assert session.scalar(select(LowConfidenceQuestion)) is None
