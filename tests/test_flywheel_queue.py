import asyncio

import pytest
from sqlalchemy import select

from retailq.errors import ServiceError
from retailq.flywheel.models import ReviewQueueItem
from retailq.knowledge.rag_models import LowConfidenceQuestion


pytestmark = [pytest.mark.mysql, pytest.mark.anyio]


def pool_entry(database, question):
    with database.sessions.begin() as session:
        row = LowConfidenceQuestion(raw_question=question, source='retrieval_low_conf')
        session.add(row)
        session.flush()
        return row.id


def rows(database):
    with database.sessions() as session:
        reviews = session.scalars(select(ReviewQueueItem).order_by(ReviewQueueItem.id)).all()
        source = session.scalars(select(LowConfidenceQuestion).order_by(LowConfidenceQuestion.id)).all()
        return [(review.id, review.occurrence_count, review.review_status) for review in reviews], [
            pool.matched_review_id for pool in source
        ]


class SameGap:
    async def normalize(self, question, retrieved_chunks):
        from retailq.flywheel.model import NormalizedGap

        assert retrieved_chunks == []
        return NormalizedGap(question='积分有效期是多久？', suggested_answer='待人工核对积分规则。')

    async def match(self, question, candidates):
        return candidates[0].review_id


async def test_two_workers_apply_one_pool_row_once(test_database):
    from retailq.flywheel.queue import FlywheelQueue

    first = pool_entry(test_database, '积分啥时候作废？')
    first_worker = FlywheelQueue(test_database, SameGap())
    second_worker = FlywheelQueue(test_database, SameGap())
    results = await asyncio.gather(first_worker.process_batch(limit=20), second_worker.process_batch(limit=20))
    assert sum(result.processed for result in results) == 1
    pending, ids = rows(test_database)
    assert len(pending) == 1 and pending[0][1:] == (1, '待审')
    assert ids == [pending[0][0]]
    assert first > 0

    pool_entry(test_database, '积分什么时候到期？')
    restarted_worker = FlywheelQueue(test_database, SameGap())
    result = await restarted_worker.process_batch(limit=20)
    assert (result.created, result.merged, result.failed) == (0, 1, 0)
    pending, ids = rows(test_database)
    assert pending == [(ids[0], 2, '待审')]
    assert ids == [ids[0], ids[0]]


async def test_one_off_processing_after_id_leaves_older_pool_rows_untouched(test_database):
    from retailq.flywheel.queue import FlywheelQueue

    old = pool_entry(test_database, '旧问题')
    pool_entry(test_database, '验收问题')
    worker = FlywheelQueue(test_database, SameGap())
    assert (await worker.process_batch(limit=1, after_id=old)).created == 1
    assert rows(test_database)[1][0] is None
    assert (await worker.process_batch(limit=1)).merged == 1


async def test_rechecks_matched_row_after_review_change(test_database):
    from retailq.flywheel.queue import FlywheelQueue

    with test_database.sessions.begin() as session:
        candidate = ReviewQueueItem(normalized_question='积分有效期是多久？')
        session.add(candidate)
        session.flush()
        rejected_id = candidate.id
    pool_entry(test_database, '积分多久过期？')

    class ConcurrentReview(SameGap):
        async def match(self, question, candidates):
            with test_database.sessions.begin() as session:
                session.get(ReviewQueueItem, rejected_id).review_status = '驳回'
            return candidates[0].review_id

    result = await FlywheelQueue(test_database, ConcurrentReview()).process_batch(limit=20)
    assert (result.created, result.merged, result.failed) == (1, 0, 0)
    pending, ids = rows(test_database)
    assert pending == [(rejected_id, 1, '驳回'), (ids[0], 1, '待审')]


async def test_bad_model_result_leaves_source_retryable_and_allows_later_rows(test_database):
    from retailq.flywheel.queue import FlywheelQueue

    with test_database.sessions.begin() as session:
        session.add(ReviewQueueItem(normalized_question='积分有效期是多久？'))
    pool_entry(test_database, '先来的失败问题')
    pool_entry(test_database, '后来的可归并问题')

    class FirstFailure(SameGap):
        async def normalize(self, question, chunks):
            if question.startswith('先来'):
                raise ServiceError('model_unavailable', 503, 'temporary')
            return await super().normalize(question, chunks)

    worker = FlywheelQueue(test_database, FirstFailure())
    assert (await worker.process_batch(limit=1)).failed == 1
    assert (await worker.process_batch(limit=1)).merged == 1
    pending, ids = rows(test_database)
    assert pending == [(ids[1], 2, '待审')]
    assert ids[0] is None

    class FabricatedId(SameGap):
        async def match(self, question, candidates):
            return candidates[0].review_id + 1000

    assert (await FlywheelQueue(test_database, FabricatedId()).process_batch(limit=20)).failed == 1
    assert rows(test_database)[1][0] is None
