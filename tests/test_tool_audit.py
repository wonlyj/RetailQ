import asyncio
import time

import pytest
from sqlalchemy import select


@pytest.mark.mysql
@pytest.mark.anyio
async def test_audit_without_conversation_and_bounded_summary(test_database):
    from retailq.tools.audit import ToolAuditRecord,ToolAuditWriter
    from retailq.tools.models import ToolAuditLog
    writer=ToolAuditWriter(test_database)
    assert await writer.write(ToolAuditRecord(tool_name='测试',tool_source='builtin',status='校验拦下',
        arguments={'内容':'中文'},result_summary='中'*5000,error_message='错'*600))
    with test_database.sessions() as s:
        row=s.scalar(select(ToolAuditLog).where(ToolAuditLog.tool_name=='测试'))
        assert row.conversation_id is None and row.arguments=={'内容':'中文'}
        assert len(row.result_summary)==4096 and len(row.error_message)==512
    await writer.drain()


@pytest.mark.anyio
async def test_audit_timeout_returns_while_tracked_write_finishes(monkeypatch):
    from retailq.tools.audit import ToolAuditRecord,ToolAuditWriter
    writer=ToolAuditWriter(None,timeout_seconds=.01)
    finished=[]
    def slow(record):time.sleep(.10);finished.append(record.tool_name)
    monkeypatch.setattr(writer,'_write',slow)
    start=time.monotonic()
    assert await writer.write(ToolAuditRecord(tool_name='probe',tool_source='builtin',status='失败')) is False
    assert time.monotonic()-start < .08
    assert writer.pending
    await writer.drain()
    assert finished==['probe']


@pytest.mark.anyio
async def test_audit_storage_failure_does_not_escape(caplog):
    from retailq.tools.audit import ToolAuditRecord,ToolAuditWriter
    class Broken:
        def sessions(self):raise OSError('secret-connection')
    writer=ToolAuditWriter(Broken(),timeout_seconds=.05)
    assert await writer.write(ToolAuditRecord(tool_name='probe',tool_source='builtin',status='失败')) is False
    assert 'secret-connection' not in caplog.text
    await writer.drain()
