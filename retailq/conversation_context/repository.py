"""Short transactions for monotonic context anchors and append-only segments."""
from sqlalchemy import select

from retailq.errors import ServiceError
from retailq.models import Message
from retailq.repositories import ChatRepository, database_errors
from retailq.workflow.models import WorkflowTurn
from retailq.conversation_context.models import ConversationSummary
from retailq.conversation_context.contracts import ContextSnapshot, SummarySegment


def segment_view(row):
    return SummarySegment(row.segment_no,row.from_msg_id,row.upto_msg_id,row.content,
                          row.input_tokens_estimate,row.output_tokens_estimate)


def complete_ranges(session, cid):
    rows = session.scalars(select(Message).where(Message.conversation_id==cid).order_by(Message.id)).all()
    turns = {t.user_message_id:t for t in session.scalars(select(WorkflowTurn).where(WorkflowTurn.conversation_id==cid)).all()}
    groups = []
    for message in rows:
        if message.role == 'user':
            groups.append([message])
        elif groups:
            groups[-1].append(message)
    result = []
    for group in groups:
        user = group[0]
        turn = turns.get(user.id)
        if turn is not None:
            final_id = turn.final_message_id if turn.status in ('completed','limited') else None
            if final_id is None and turn.status in ('failed','interrupted','cancelled'):
                final_id = user.id  # Terminal request remains an unresolved fact; never fabricate an answer.
        else:
            answers = [m for m in group[1:] if m.role=='assistant' and m.content and not m.tool_calls]
            final_id = answers[-1].id if answers else user.id  # Legacy disconnected request: unresolved terminal coverage.
        result.append((user.id,final_id))
    return result


class ContextRepository:
    def __init__(self,database):
        self.database = database

    @database_errors
    def load_snapshot(self,cid,user_id):
        with self.database.sessions() as session:
            row = ChatRepository._owned(session,cid,user_id)
            segments = session.scalars(select(ConversationSummary).where(ConversationSummary.conversation_id==cid)
                                      .order_by(ConversationSummary.segment_no)).all()
            return ContextSnapshot(cid,user_id,row.summary_upto_msg_id,row.layer1_from_msg_id,
                                   tuple(segment_view(s) for s in segments))

    @database_errors
    def advance_layer1(self,cid,user_id,*,expected_from,new_from):
        with self.database.sessions.begin() as session:
            row = ChatRepository._owned(session,cid,user_id,lock=True)
            if row.layer1_from_msg_id != expected_from:
                return False
            ranges = complete_ranges(session,cid)
            starts = [start for start,_ in ranges]
            if (new_from not in starts or (expected_from is not None and new_from<expected_from)
                    or (row.summary_upto_msg_id is not None and new_from<=row.summary_upto_msg_id)
                    or any(end is None for start,end in ranges if (expected_from is None or start>=expected_from) and start<new_from)):
                raise ServiceError('context_boundary_invalid',409,'上下文边界必须按已完成整轮向前推进。')
            row.layer1_from_msg_id = new_from
            return True

    @database_errors
    def append_summary(self,batch,result):
        with self.database.sessions.begin() as session:
            row = ChatRepository._owned(session,batch.conversation_id,batch.user_id,lock=True)
            if row.summary_upto_msg_id != batch.expected_summary_upto_msg_id:
                return None
            if (row.layer1_from_msg_id is None or row.layer1_from_msg_id<batch.captured_layer1_from_msg_id
                    or batch.upto_msg_id>=batch.captured_layer1_from_msg_id):
                raise ServiceError('context_boundary_invalid',409,'摘要覆盖范围越过捕获的原文层边界。')
            ranges = [(start,end) for start,end in complete_ranges(session,batch.conversation_id)
                      if start>(row.summary_upto_msg_id or 0) and start<batch.captured_layer1_from_msg_id]
            if (not ranges or ranges[0][0]!=batch.from_msg_id or ranges[-1][1]!=batch.upto_msg_id
                    or any(end is None or end>batch.upto_msg_id for _,end in ranges)):
                raise ServiceError('context_boundary_invalid',409,'摘要必须覆盖捕获范围内连续的已完成整轮。')
            if not isinstance(result.content,str) or len(result.content)>200:
                raise ServiceError('context_summary_invalid',502,'摘要格式或长度无效。')
            last = session.scalar(select(ConversationSummary).where(ConversationSummary.conversation_id==batch.conversation_id)
                                  .order_by(ConversationSummary.segment_no.desc()).limit(1))
            segment = ConversationSummary(conversation_id=batch.conversation_id,segment_no=last.segment_no+1 if last else 1,
                from_msg_id=batch.from_msg_id,upto_msg_id=batch.upto_msg_id,content=result.content,
                input_tokens_estimate=result.input_tokens_estimate,output_tokens_estimate=result.output_tokens_estimate)
            session.add(segment);session.flush()
            row.summary_upto_msg_id = batch.upto_msg_id
            return segment_view(segment)
