"""Write a downvote and its source turn in one conversation transaction."""
import json

from sqlalchemy import select

from retailq.errors import ServiceError
from retailq.flywheel.evidence import recover_citations, recover_workflow_evidence
from retailq.knowledge.rag_models import LowConfidenceQuestion
from retailq.models import Message
from retailq.repositories import ChatRepository, database_errors
from retailq.workflow.models import WorkflowTurn


def _missing_reply():
    return ServiceError('feedback_reply_not_found', 404, '未找到可评价的已完成答复。')


def _add_pool(session, conversation_id, question, chunks, reason):
    record = LowConfidenceQuestion(
        conversation_id=conversation_id, raw_question=question, source='user_feedback',
        retrieved_chunks=chunks, reason=reason,
    )
    session.add(record)
    session.flush()
    return record.id


class FeedbackRepository:
    def __init__(self, database):
        self.database = database

    @database_errors
    def downvote(self, conversation_id: int, message_id: int, user_id: str) -> int:
        with self.database.sessions.begin() as session:
            # Match WorkflowRepository._turn and legacy finalization's parent lock.
            ChatRepository._owned(session, conversation_id, user_id, lock=True)
            reply = session.get(Message, message_id)
            if (reply is None or reply.conversation_id != conversation_id or reply.role != 'assistant'
                    or not reply.content or reply.tool_calls):
                raise _missing_reply()
            turn = session.scalar(select(WorkflowTurn).where(
                WorkflowTurn.conversation_id == conversation_id,
                WorkflowTurn.final_message_id == message_id,
            ).with_for_update())
            if turn is None:
                return self._legacy_feedback(session, reply)
            user = session.get(Message, turn.user_message_id)
            if (turn.status not in ('completed', 'limited') or user is None
                    or user.conversation_id != conversation_id or user.role != 'user' or not user.content):
                raise _missing_reply()
            prior = turn.payload.get('user_feedback_pool_id')
            if prior is not None:
                return prior
            pool_id = _add_pool(session, conversation_id, user.content,
                                recover_workflow_evidence(turn.payload), '用户反馈未解决')
            turn.payload = {**turn.payload, 'user_feedback_pool_id': pool_id}
            return pool_id

    @staticmethod
    def _legacy_feedback(session, reply):
        cid = reply.conversation_id
        user = session.scalar(select(Message).where(
            Message.conversation_id == cid, Message.role == 'user', Message.id < reply.id,
        ).order_by(Message.id.desc()).limit(1))
        if user is None or not user.content or session.scalar(
            select(WorkflowTurn.turn_id).where(WorkflowTurn.user_message_id == user.id)
        ) is not None:
            raise _missing_reply()
        reason = f'用户反馈未解决 [assistant_message:{reply.id}]'
        existing = session.scalar(select(LowConfidenceQuestion.id).where(
            LowConfidenceQuestion.conversation_id == cid, LowConfidenceQuestion.source == 'user_feedback',
            LowConfidenceQuestion.reason == reason,
        ))
        if existing is not None:
            return existing
        rows = session.scalars(select(Message).where(
            Message.conversation_id == cid, Message.id > user.id, Message.id < reply.id,
        ).order_by(Message.id)).all()
        calls = set()
        chunks = recover_citations([])
        for row in rows:
            if row.role == 'assistant':
                if row.content and not row.tool_calls:
                    raise _missing_reply()
                calls.update(call['id'] for call in row.tool_calls or []
                             if isinstance(call, dict) and isinstance(call.get('id'), str)
                             and isinstance(call.get('function'), dict)
                             and call['function'].get('name') == 'query_faq')
            if row.role != 'tool' or row.tool_call_id not in calls:
                continue
            try:
                receipt = json.loads(row.content)
            except (TypeError, ValueError):
                continue
            if not isinstance(receipt, dict):
                continue
            final = receipt.get('rag_finalization') or {}
            if not isinstance(final, dict) or final.get('assistant_message_id') != reply.id:
                continue
            if 'retrieved_chunks' in receipt:
                chunks = receipt['retrieved_chunks']
            else:
                evidence = receipt.get('rag_evidence')
                if isinstance(evidence, dict):
                    chunks = recover_citations(evidence.get('citations'))
        return _add_pool(session, cid, user.content, chunks, reason)
