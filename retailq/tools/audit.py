"""Best-effort bounded audit queue; a failure never changes a tool outcome."""
import asyncio
from dataclasses import asdict, dataclass
import logging

from retailq.tools.models import ToolAuditLog

logger=logging.getLogger('retailq.tools')


@dataclass(frozen=True)
class ToolAuditRecord:
    tool_name: str
    tool_source: str
    status: str
    conversation_id: int | None = None
    tool_call_id: str | None = None
    mcp_server: str | None = None
    arguments: object = None
    result_summary: str | None = None
    error_message: str | None = None
    retry_count: int = 0
    duration_ms: int | None = None


class ToolAuditWriter:
    def __init__(self,database,*,timeout_seconds: float=1.0):
        self.database=database
        self.timeout_seconds=timeout_seconds
        self.pending=set()

    def _write(self,record):
        values=asdict(record)
        for key,limit in (('result_summary',4096),('error_message',512),('tool_name',128),('tool_call_id',64),('mcp_server',64)):
            if values[key] is not None:values[key]=values[key][:limit]
        # sessions are always independent from business transactions.
        with self.database.sessions() as session:
            with session.begin():session.add(ToolAuditLog(**values))

    async def write(self,record: ToolAuditRecord) -> bool:
        if len(self.pending)>=8:
            logger.warning('tool audit skipped: queue full')
            return False
        async def run():
            try:
                await asyncio.to_thread(self._write,record)
                return True
            except Exception as exc:
                logger.warning('tool audit failed: %s',type(exc).__name__)
                return False
        task=asyncio.create_task(run());self.pending.add(task);task.add_done_callback(self.pending.discard)
        try:return await asyncio.wait_for(asyncio.shield(task),self.timeout_seconds)
        except TimeoutError:
            logger.warning('tool audit timeout')
            return False

    async def drain(self):
        if self.pending:await asyncio.gather(*tuple(self.pending),return_exceptions=True)
