from datetime import datetime

from sqlalchemy import DateTime, Index, JSON, String, Text, text
from sqlalchemy.dialects.mysql import BIGINT, ENUM, INTEGER
from sqlalchemy.orm import Mapped, mapped_column

from retailq.models import Base


class ReviewQueueItem(Base):
    __tablename__ = 'review_queue'
    __table_args__ = (Index('idx_review_status', 'review_status'),)

    id: Mapped[int] = mapped_column(BIGINT(unsigned=True), primary_key=True, autoincrement=True)
    normalized_question: Mapped[str] = mapped_column(String(512))
    ai_suggested_answer: Mapped[str | None] = mapped_column(Text)
    occurrence_count: Mapped[int] = mapped_column(INTEGER(unsigned=True), server_default=text('1'))
    review_status: Mapped[str] = mapped_column(ENUM('待审', '通过', '驳回'), server_default='待审')
    approved_answer: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=text('CURRENT_TIMESTAMP'))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=text('CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP'),
    )


class EvalRun(Base):
    __tablename__ = 'eval_runs'
    __table_args__ = (Index('idx_created_at', 'created_at'),)

    id: Mapped[int] = mapped_column(BIGINT(unsigned=True), primary_key=True, autoincrement=True)
    triggered_by: Mapped[str] = mapped_column(ENUM('定时', '手动'), server_default='定时')
    dataset_size: Mapped[int] = mapped_column(INTEGER(unsigned=True))
    metrics: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=text('CURRENT_TIMESTAMP'))
