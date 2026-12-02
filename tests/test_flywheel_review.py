from dataclasses import replace
from threading import Event
from types import SimpleNamespace
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import select

from retailq.app import create_app
from retailq.config import Settings
from retailq.coordination import Coordinator, RuntimeIdentity
from retailq.errors import ServiceError
from retailq.flywheel.models import ReviewQueueItem
from retailq.knowledge.corpus import CorpusPlan, CorpusStore
from retailq.knowledge.corpus_import import CorpusImporter, ReviewApprovalResolver
from retailq.knowledge.indexing import IndexBuilder
from retailq.knowledge.milvus_store import MilvusKnowledgeStore
from retailq.knowledge.models import KnowledgeChunk
from retailq.knowledge.rag_models import LowConfidenceQuestion
from retailq.knowledge.repository import KnowledgeRepository
from retailq.knowledge.review_repository import ReviewRepository
from retailq.knowledge.review_store import ReviewStore
from tests.support.knowledge import TestBudget
from tests.support.milvus import require_isolated_milvus


pytestmark = pytest.mark.mysql


def seed_gap(database):
    with database.sessions.begin() as session:
        item = ReviewQueueItem(normalized_question='演示积分有效期多久？',
                               ai_suggested_answer='待人工核对。', occurrence_count=2)
        session.add(item)
        session.flush()
        session.add_all((
            LowConfidenceQuestion(raw_question='积分啥时候到期？', source='retrieval_low_conf',
                                  matched_review_id=item.id, retrieved_chunks=[]),
            LowConfidenceQuestion(raw_question='积分会失效吗？', source='user_feedback',
                                  matched_review_id=item.id),
        ))
        return item.id


def local_console(client_ip):
    settings = Settings(mysql_port=3307, mysql_database='retailq_test', flywheel_enabled=True,
                        openai_api_key='', knowledge_enabled=False)
    return TestClient(create_app(settings), base_url='http://localhost', client=(client_ip, 58888))


def test_review_detail_exposes_each_linked_occurrence(test_database):
    review_id = seed_gap(test_database)
    with local_console('127.0.0.1') as client:
        listing = client.get('/api/flywheel/reviews?status=pending')
        detail = client.get(f'/api/flywheel/reviews/{review_id}')
    assert listing.status_code == detail.status_code == 200, detail.text
    assert listing.json()['items'][0]['occurrence_count'] == 2
    assert detail.headers['cache-control'] == 'no-store'
    assert [(row['raw_question'], row['source'], row['retrieved_chunks']) for row in detail.json()['sources']] == [
        ('积分啥时候到期？', 'retrieval_low_conf', []),
        ('积分会失效吗？', 'user_feedback', None),
    ]


def test_review_access_and_conflicting_decisions(test_database):
    review_id = seed_gap(test_database)
    path = f'/api/flywheel/reviews/{review_id}/decision'
    headers = {'origin': 'http://localhost', 'x-retailq-console': '1'}
    with local_console('192.0.2.10') as remote:
        assert remote.get('/api/flywheel/reviews').status_code == 403
    with local_console('127.0.0.1') as client:
        assert client.post(path, json={'decision': 'reject'}).status_code == 403
        for _ in range(2):
            response = client.post(path, headers=headers, json={'decision': 'reject'})
            assert response.status_code == 200, response.text
            assert response.json()['review_status'] == '驳回'
        response = client.post(path, headers=headers, json={
            'decision': 'approve', 'approved_answer': '一年。', 'category': '积分',
        })
        assert response.status_code == 409, response.text
    with test_database.sessions() as session:
        assert session.scalar(select(KnowledgeChunk)) is None


@pytest.mark.standalone
def test_approve_retries_one_sql_chunk_after_vector_failure(test_database, tmp_path):
    from datetime import datetime, timezone
    from pymilvus import MilvusClient
    from retailq.flywheel.review import FlywheelApprovalStore, ReviewPublisher

    uri = 'http://127.0.0.1:19531'
    root = tmp_path / 'knowledge'
    coordinator = Coordinator(tmp_path / 'locks', RuntimeIdentity('127.0.0.1', 3307, 'retailq_test', uri, root))
    corpus = CorpusStore(root, coordinator)
    base_id = uuid4().hex
    base = CorpusPlan(base_id, 0, 'test_' + base_id, '', (), (), (), (), 'prepared')
    corpus.stage(base)
    for phase in ('sql_committed', 'indexing', 'verified'):
        old_phase, base = base.phase, replace(base, phase=phase)
        corpus.update(base, expected_phase=old_phase)
    prior = corpus.publish(base_id, expected_generation=0)
    review_id = seed_gap(test_database)
    knowledge = KnowledgeRepository(test_database)
    review_store = ReviewStore(root, clock=lambda: datetime.now(timezone.utc), coordinator=coordinator)
    budget = TestBudget()
    store = FlywheelApprovalStore(test_database, review_store)
    importer = CorpusImporter(knowledge, corpus, budget, approval_resolver=ReviewApprovalResolver(
        review_store, ReviewRepository(knowledge), extra_approvals=store.approved_ids,
    ), staged_approvals=store.staged_ids)

    class Embedding:
        fail = True

        def embed(self, texts):
            if self.fail:
                raise RuntimeError('embedding outage at the vector boundary')
            return [[1.0] + [0.0] * 1023 for _ in texts]

    class Lease:
        def close(self):
            pass

    added_collections = set()

    def vector_store(name):
        require_isolated_milvus(uri, name)
        added_collections.add(name)
        return MilvusKnowledgeStore(uri, {'model': 'ch09-test'}, collection=name)

    embedding = Embedding()
    builder = IndexBuilder(knowledge, corpus, importer, coordinator, embedding, vector_store)
    runtime = SimpleNamespace(corpus=corpus, review_store=review_store, index_builder=builder,
                              service=SimpleNamespace(budget=budget), reserve_maintenance=Lease)
    try:
        publisher = ReviewPublisher(test_database, runtime)
        with pytest.raises(ServiceError):
            publisher.publish(review_id, '演示规则：有效期一年。', '积分')
        with test_database.sessions() as session:
            original = session.scalar(select(KnowledgeChunk)).id
            assert session.get(ReviewQueueItem, review_id).review_status == '待审'
        assert corpus.active() == prior

        embedding.fail = False
        restarted = ReviewPublisher(test_database, runtime)
        with test_database.sessions.begin() as session:
            next_review = ReviewQueueItem(normalized_question='配件怎么购买？', ai_suggested_answer='问客服。')
            session.add(next_review)
            session.flush()
            next_id = next_review.id
        other = restarted.publish(next_id, '演示规则：联系在线客服。', '配件')
        assert corpus.active().approved_ids == (other,)
        assert restarted.publish(review_id, '演示规则：有效期一年。', '积分') == original
        assert restarted.publish(review_id, '演示规则：有效期一年。', '积分') == original
        assert corpus.active().approved_ids == (original, other)
        actual_store = vector_store(corpus.active().collection)
        try:
            assert original in actual_store.fingerprints([original])
        finally:
            actual_store.close()
        with test_database.sessions() as session:
            assert set(session.scalars(select(KnowledgeChunk.id))) == {original, other}
            assert session.get(ReviewQueueItem, review_id).review_status == '通过'
        with pytest.raises(ServiceError):
            restarted.publish(review_id, '改成两年。', '积分')
    finally:
        milvus = MilvusClient(uri)
        try:
            for collection in added_collections:
                require_isolated_milvus(uri, collection)
                if milvus.has_collection(collection):
                    milvus.drop_collection(collection)
        finally:
            milvus.close()
