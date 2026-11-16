"""Chapter-eight audit mapping, deliberately without foreign keys."""
from datetime import datetime
from sqlalchemy import DateTime, Index, JSON, Text, text
from sqlalchemy.dialects.mysql import BIGINT, ENUM, INTEGER, TINYINT, VARCHAR
from sqlalchemy.orm import Mapped, mapped_column
from retailq.models import Base


class ToolAuditLog(Base):
    __tablename__ = 'tool_audit_logs'
    __table_args__ = (Index('idx_conversation_id','conversation_id'),Index('idx_tool_name','tool_name'),
        Index('idx_status','status'),{'mysql_engine':'InnoDB','mysql_charset':'utf8mb4'})
    id: Mapped[int] = mapped_column(BIGINT(unsigned=True),primary_key=True,autoincrement=True)
    conversation_id: Mapped[int | None] = mapped_column(BIGINT(unsigned=True))
    tool_call_id: Mapped[str | None] = mapped_column(VARCHAR(64))
    tool_name: Mapped[str] = mapped_column(VARCHAR(128))
    tool_source: Mapped[str] = mapped_column(ENUM('builtin','mcp'))
    mcp_server: Mapped[str | None] = mapped_column(VARCHAR(64))
    arguments: Mapped[dict | None] = mapped_column(JSON)
    result_summary: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(ENUM('成功','失败','超时','校验拦下','权限拒绝'))
    error_message: Mapped[str | None] = mapped_column(VARCHAR(512))
    retry_count: Mapped[int] = mapped_column(TINYINT(unsigned=True),server_default=text('0'))
    duration_ms: Mapped[int | None] = mapped_column(INTEGER(unsigned=True))
    created_at: Mapped[datetime] = mapped_column(DateTime,server_default=text('CURRENT_TIMESTAMP'))
