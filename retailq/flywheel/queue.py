"""Consume unmatched problem rows and atomically assign one review record."""
from dataclasses import dataclass
from functools import partial
import logging

from anyio import from_thread, to_thread
from sqlalchemy import select

from retailq.errors import ServiceError
from retailq.flywheel.locks import try_mysql_lock
from retailq.flywheel.model import PendingGap
from retailq.flywheel.models import ReviewQueueItem
from retailq.knowledge.rag_models import LowConfidenceQuestion
from retailq.repositories import database_errors


logger = logging.getLogger(__name__)
MODEL_PAGE_SIZE = 8


@dataclass(frozen=True)
class BatchResult:
    processed: int = 0
    merged: int = 0
    created: int = 0
    failed: int = 0


class FlywheelQueue:
    def __init__(self, database, model):
        self.database, self.model = database, model
        self._cursor = 0

    async def process_batch(self, *, limit: int, after_id: int | None = None) -> BatchResult:
        if not 1 <= limit <= 100 or after_id is not None and not 0 <= after_id < 2**64:
            raise ValueError('require a batch limit in 1..100 and a valid pool ID')
        return await to_thread.run_sync(partial(self._process_batch, limit, after_id))

    @database_errors
    def _process_batch(self, limit: int, after_id: int | None) -> BatchResult:
        with try_mysql_lock(self.database, 'queue') as acquired:
            if not acquired:
                return BatchResult()
            with self.database.sessions() as session:
                source = LowConfidenceQuestion
                ids = list(session.scalars(select(source.id).where(
                    source.matched_review_id.is_(None), source.id > (self._cursor if after_id is None else after_id),
                ).order_by(source.id).limit(limit)))
            created = merged = failed = 0
            for pool_id in ids:
                if after_id is None:
                    self._cursor = pool_id
                try:
                    outcome = self._process_row(pool_id)
                except ServiceError as exc:
                    logger.warning('flywheel item failed pool_id=%s code=%s', pool_id, exc.code)
                    failed += 1
                    continue
                if outcome == 'created':
                    created += 1
                elif outcome == 'merged':
                    merged += 1
            if after_id is None and len(ids) < limit:
                self._cursor = 0
            return BatchResult(created + merged, merged, created, failed)

    def _process_row(self, pool_id):
        with self.database.sessions() as session:
            source = session.get(LowConfidenceQuestion, pool_id)
            if source is None or source.matched_review_id is not None:
                return 'done'
            raw = source.raw_question
            snapshot = source.retrieved_chunks
            chunks = snapshot.get('chunks') if isinstance(snapshot, dict) else snapshot
        gap = from_thread.run(self.model.normalize, raw, chunks or [])
        for _ in range(3):
            match = self._match(gap.question)
            outcome = self._commit(pool_id, gap, match)
            if outcome is not None:
                return outcome
        raise ServiceError('flywheel_review_changed', 409, '待审候选连续变化，保留问题原话以便重试。')

    def _match(self, question):
        after = 0
        item = ReviewQueueItem
        while True:
            with self.database.sessions() as session:
                page = tuple(PendingGap(key, value) for key, value in session.execute(
                    select(item.id, item.normalized_question).where(item.id > after, item.review_status == '待审')
                    .order_by(item.id).limit(MODEL_PAGE_SIZE)
                ))
            if not page:
                return None
            match = from_thread.run(self.model.match, question, page)
            if match is not None:
                if type(match) is not int or match not in {candidate.review_id for candidate in page}:
                    raise ServiceError('flywheel_match_invalid', 502, '查重结果指向候选队列之外，请重试。')
                return match
            after = page[-1].review_id

    def _commit(self, pool_id, gap, match):
        with self.database.sessions.begin() as session:
            source = session.get(LowConfidenceQuestion, pool_id, with_for_update=True)
            if source is None or source.matched_review_id is not None:
                return 'done'
            if match is None:
                review = ReviewQueueItem(normalized_question=gap.question, ai_suggested_answer=gap.suggested_answer)
                session.add(review)
                session.flush()
                outcome = 'created'
            else:
                review = session.get(ReviewQueueItem, match, with_for_update=True)
                if review is None or review.review_status != '待审':
                    return None
                review.occurrence_count += 1
                outcome = 'merged'
            source.matched_review_id = review.id
            return outcome
