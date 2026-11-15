from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, Text, text
from sqlalchemy.dialects.mysql import BIGINT, INTEGER
from sqlalchemy.orm import Mapped, mapped_column

from retailq.models import Base


class ConversationSummary(Base):
    __tablename__ = 'conversation_summaries'
    __table_args__ = (
        Index('uq_context_segment', 'conversation_id', 'segment_no', unique=True),
        Index('uq_context_coverage', 'conversation_id', 'upto_msg_id', unique=True),
    )
    id: Mapped[int] = mapped_column(BIGINT(unsigned=True), primary_key=True, autoincrement=True)
    conversation_id: Mapped[int] = mapped_column(BIGINT(unsigned=True), ForeignKey('conversations.id'))
    segment_no: Mapped[int] = mapped_column(INTEGER(unsigned=True))
    from_msg_id: Mapped[int] = mapped_column(BIGINT(unsigned=True))
    upto_msg_id: Mapped[int] = mapped_column(BIGINT(unsigned=True))
    content: Mapped[str] = mapped_column(Text)
    input_tokens_estimate: Mapped[int] = mapped_column(INTEGER(unsigned=True))
    output_tokens_estimate: Mapped[int] = mapped_column(INTEGER(unsigned=True))
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=text('CURRENT_TIMESTAMP'))
