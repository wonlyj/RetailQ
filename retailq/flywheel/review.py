"""Human decisions, durable approval identity, and chapter-three publication."""
from hashlib import sha256
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select

from retailq.errors import ServiceError
from retailq.flywheel.locks import try_mysql_lock
from retailq.flywheel.models import ReviewQueueItem
from retailq.knowledge.contracts import ChunkDraft
from retailq.knowledge.corpus import is_active
from retailq.knowledge.models import KnowledgeChunk
from retailq.knowledge.rag_models import LowConfidenceQuestion
from retailq.knowledge.repository import record
from retailq.knowledge.review_contracts import normalize_category
from retailq.knowledge.review_repository import insert_approved_faq
from retailq.knowledge.text import content_fingerprint, embedding_text
from retailq.repositories import database_errors


STATUS = {'pending': '待审', 'approved': '通过', 'rejected': '驳回'}


def _conflict():
    return ServiceError('flywheel_review_conflict', 409, '该缺口已有其他审核决定或落库记录冲突，请刷新核查。')


def _marker(review_id):
    return f'飞轮审核 / {review_id}'


class ApprovalReceipt(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, frozen=True)
    review_id: int = Field(gt=0)
    question: str
    answer: str
    category: str
    chunk_id: int | None = Field(default=None, gt=0, lt=2**63)
    publication_state: Literal['pending', 'failed', 'published'] = 'pending'

    def draft(self):
        return ChunkDraft(self.category, self.question, self.answer, _marker(self.review_id), 'faq')


class FlywheelApprovalStore:
    def __init__(self, database, review_store):
        self.database, self.review_store = database, review_store

    def _path(self, review_id):
        return self.review_store._path('flywheel', f'{review_id}.json')

    def get(self, review_id):
        path = self._path(review_id)
        if not path.exists():
            return None
        receipt = self.review_store._read(path, ApprovalReceipt)
        if receipt.review_id != review_id:
            raise _conflict()
        return receipt

    def save(self, receipt):
        self.review_store._write(self._path(receipt.review_id), receipt)

    @database_errors
    def _resolved_ids(self, *, staged_only):
        directory = self.review_store._path('flywheel')
        receipts = [self.get(int(path.stem)) for path in directory.glob('*.json') if path.stem.isdecimal()]
        ids = []
        with self.database.sessions() as session:
            for receipt in receipts:
                if receipt is None:
                    continue
                review = session.get(ReviewQueueItem, receipt.review_id)
                if (review is None or review.review_status not in ('待审', '通过')
                        or review.normalized_question != receipt.question):
                    raise _conflict()
                if receipt.chunk_id is None:
                    chunks = session.scalars(select(KnowledgeChunk).where(
                        KnowledgeChunk.section_path == _marker(receipt.review_id),
                    )).all()
                    if not chunks and review.review_status == '待审':
                        continue
                    if len(chunks) != 1:
                        raise _conflict()
                    chunk = chunks[0]
                else:
                    chunk = session.get(KnowledgeChunk, receipt.chunk_id)
                if chunk is None or record(chunk).draft != receipt.draft():
                    raise _conflict()
                if staged_only and review.review_status == '通过':
                    continue
                ids.append(chunk.id)
        return tuple(ids)

    def approved_ids(self):
        return self._resolved_ids(staged_only=False)

    def staged_ids(self):
        return self._resolved_ids(staged_only=True)


def _summary(row):
    return {
        'id': str(row.id), 'normalized_question': row.normalized_question,
        'ai_suggested_answer': row.ai_suggested_answer, 'occurrence_count': row.occurrence_count,
        'review_status': row.review_status, 'approved_answer': row.approved_answer,
        'created_at': row.created_at.isoformat(), 'updated_at': row.updated_at.isoformat(),
    }


class ReviewPublisher:
    def __init__(self, database, knowledge):
        self.database, self.knowledge = database, knowledge
        self.approvals = FlywheelApprovalStore(database, knowledge.review_store) if knowledge is not None else None

    @staticmethod
    def _review(session, review_id, *, lock=False):
        row = session.get(ReviewQueueItem, review_id, with_for_update=lock)
        if row is None:
            raise ServiceError('flywheel_review_not_found', 404, '待审缺口不存在。')
        return row

    @database_errors
    def list(self, status: str, offset: int, limit: int) -> dict:
        with self.database.sessions() as session:
            item = ReviewQueueItem
            statement = select(item)
            if status != 'all':
                statement = statement.where(item.review_status == STATUS[status])
            count = session.scalar(select(func.count()).select_from(statement.subquery()))
            rows = session.scalars(statement.order_by(item.occurrence_count.desc(), item.id).offset(offset).limit(limit))
            return {'items': [_summary(row) for row in rows], 'total': count, 'offset': offset, 'limit': limit}

    @database_errors
    def detail(self, review_id: int) -> dict:
        with self.database.sessions() as session:
            item = self._review(session, review_id)
            source = LowConfidenceQuestion
            rows = session.scalars(select(source).where(source.matched_review_id == item.id).order_by(source.id))
            sources = [{
                'id': str(row.id), 'raw_question': row.raw_question, 'source': row.source,
                'retrieved_chunks': row.retrieved_chunks, 'created_at': row.created_at.isoformat(),
            } for row in rows]
            receipt = self.approvals.get(review_id) if self.approvals else None
            state = 'published' if item.review_status == '通过' else receipt.publication_state if receipt else None
            return {
                **_summary(item), 'sources': sources, 'publication_state': state,
                'chunk_id': str(receipt.chunk_id) if receipt and state == 'published' else None,
                'pending_approval': {'approved_answer': receipt.answer, 'category': receipt.category}
                if receipt and state in ('pending', 'failed') else None,
            }

    @database_errors
    def reject(self, review_id: int) -> None:
        with try_mysql_lock(self.database, f'review:{review_id}') as acquired:
            if not acquired:
                raise _conflict()
            with self.database.sessions.begin() as session:
                item = self._review(session, review_id, lock=True)
                if item.review_status == '通过' or self.approvals and self.approvals.get(review_id):
                    raise _conflict()
                item.review_status = '驳回'

    @database_errors
    def publish(self, review_id: int, approved_answer: str, category: str) -> int:
        try:
            category = normalize_category(category)
            answer = approved_answer.strip()
            if not answer or len(answer.encode('utf-8')) > 60000:
                raise ValueError('invalid approved answer')
        except (ValueError, TypeError) as exc:
            raise ServiceError('flywheel_answer_invalid', 422, '请填写完整核准答案及知识分类。') from exc
        with try_mysql_lock(self.database, f'review:{review_id}') as acquired:
            if not acquired:
                raise _conflict()
            with self.database.sessions() as session:
                if self._review(session, review_id).review_status == '驳回':
                    raise _conflict()
            if self.knowledge is None:
                raise ServiceError('knowledge_not_configured', 503, '知识服务未就绪，暂时不能发布。')
            lease = self.knowledge.reserve_maintenance()
            try:
                return self._publish_owned(review_id, answer, category)
            finally:
                lease.close()

    def _publish_owned(self, review_id: int, answer: str, category: str) -> int:
        with self.database.sessions.begin() as session:
            item = self._review(session, review_id, lock=True)
            receipt = self.approvals.get(review_id)
            if receipt is not None and (receipt.question, receipt.answer, receipt.category) != (
                    item.normalized_question, answer, category):
                raise _conflict()
            if item.review_status == '通过' and (receipt is None or receipt.chunk_id is None):
                raise _conflict()
            if receipt is None:
                receipt = ApprovalReceipt(review_id=review_id, question=item.normalized_question,
                                          answer=answer, category=category)
            draft = receipt.draft()
            try:
                self.knowledge.service.budget.validate(embedding_text(draft))
            except ValueError as exc:
                raise ServiceError('flywheel_answer_invalid', 422, '核准知识超过单个知识块预算。') from exc
            if receipt.chunk_id is None:
                self.approvals.save(receipt)
            matches = session.scalars(select(KnowledgeChunk).where(
                KnowledgeChunk.section_path == _marker(review_id),
            ).with_for_update()).all()
            if (len(matches) > 1 or matches and record(matches[0]).draft != draft
                    or receipt.chunk_id is not None and (not matches or matches[0].id != receipt.chunk_id)):
                raise _conflict()
            chunk_id = matches[0].id if matches else insert_approved_faq(session, draft).id
        receipt = receipt.model_copy(update={'chunk_id': chunk_id, 'publication_state': 'pending'})
        self.approvals.save(receipt)

        try:
            before = self.knowledge.corpus.active()
            operation_id = sha256(f'flywheel:{review_id}:{before.corpus_hash}'.encode()).hexdigest()[:32]
            self.knowledge.index_builder.publish_approved((chunk_id,), operation_id=operation_id, _held=True)
            snapshot = self.knowledge.corpus.active()
            with self.database.sessions.begin() as session:
                target = record(session.get(KnowledgeChunk, chunk_id))
                if (chunk_id not in snapshot.approved_ids or not is_active(target, snapshot)
                        or target.vectorize_status != 'done'
                        or dict(snapshot.fingerprints).get(chunk_id) != content_fingerprint(draft)):
                    raise ServiceError('flywheel_publication_incomplete', 503, '知识已保留，索引发布未完成。')
                item = self._review(session, review_id, lock=True)
                item.approved_answer = answer
                item.review_status = '通过'
        except Exception:
            self.approvals.save(receipt.model_copy(update={'publication_state': 'failed'}))
            raise
        self.approvals.save(receipt.model_copy(update={'publication_state': 'published'}))
        return chunk_id
