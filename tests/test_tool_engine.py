import asyncio
import httpx
import pytest
from langchain_core.tools import tool
from retailq.config import Settings
from retailq.tools.runtime import ToolContext,build_registry


class AuditCollector:
    def __init__(self):self.records=[]
    async def write(self,record):self.records.append(record);return True
    async def drain(self):pass


@pytest.mark.anyio
async def test_turn_drain_does_not_await_shared_audit_shutdown():
    class SharedAudit(AuditCollector):
        async def drain(self):
            await asyncio.Event().wait()

    context=ToolContext(1,'alice')
    registry=build_registry(None,context,Settings(_env_file=None),audit=SharedAudit())
    await asyncio.wait_for(registry.drain(),.1)


@pytest.mark.anyio
async def test_validation_and_missing_confirmation_are_audited_without_execution():
    audit=AuditCollector();registry=build_registry(None,ToolContext(1,'alice'),Settings(_env_file=None),audit=audit)
    invalid=await registry.execute({'id':'bad','name':'query_order','args':{'order_id':123}})
    denied=await registry.execute({'id':'write','name':'create_ticket','args':{'description':'配送延迟','ticket_type':'投诉'}})
    assert invalid.payload['error']['details'][0]['path']=='$.order_id'
    assert denied.payload['error']['code']=='permission_denied'
    assert [r.status for r in audit.records]==['校验拦下','权限拒绝']
    assert all(r.retry_count==0 for r in audit.records)


@pytest.mark.anyio
async def test_read_timeout_retries_and_only_one_terminal_audit():
    audit=AuditCollector();calls=[]
    @tool
    async def slow(value: str) -> dict:
        """受控超时查询。"""
        calls.append(value);await asyncio.sleep(.3);return {}
    registry=build_registry(None,ToolContext(1,'alice'),Settings(_env_file=None,tool_timeout_seconds=.02),audit=audit)
    registry.register(slow,retry_safe=True)
    result=await registry.execute({'id':'slow','name':'slow','args':{'value':'中'}})
    assert result.payload['error']['code']=='tool_timeout'
    assert calls==['中','中']
    assert len(audit.records)==1 and audit.records[0].status=='超时'
    assert audit.records[0].retry_count==1 and audit.records[0].duration_ms>=40


@pytest.mark.anyio
@pytest.mark.parametrize('kind,expected_calls,code', [('empty',1,'not_found'),('permanent',1,'tool_execution_failed'),('type_error',1,'tool_execution_failed'),('network',2,None),('grouped_network',2,None)])
async def test_empty_and_permanent_failure_do_not_retry_but_network_does(kind,expected_calls,code):
    audit=AuditCollector();calls=[]
    @tool
    async def probe() -> dict:
        """受控故障分诊。"""
        calls.append(1)
        if kind=='empty':return {'found':False,'items':[]}
        if kind=='permanent':raise ValueError('secret-password')
        if kind=='type_error':raise TypeError('secret-internal-bug')
        if kind=='grouped_network' and len(calls)==1:
            import httpx
            raise ExceptionGroup('MCP network group',[httpx.ConnectError('secret-network')])
        if len(calls)==1:raise ConnectionError('secret-network')
        return {'status':'ok'}
    registry=build_registry(None,ToolContext(1,'alice'),Settings(_env_file=None),audit=audit)
    registry.register(probe,retry_safe=True)
    result=await registry.execute({'id':'probe','name':'probe','args':{}})
    assert len(calls)==expected_calls and len(audit.records)==1
    if code:assert result.payload['error']['code']==code
    else:assert result.payload['ok']
    assert 'secret' not in str(result.payload) and 'secret' not in str(audit.records)


@pytest.mark.anyio
async def test_broken_audit_never_changes_success_and_unknown_tools_are_audited():
    class Broken(AuditCollector):
        async def write(self,record):raise OSError('audit secret')
    registry=build_registry(None,ToolContext(1,'alice'),Settings(_env_file=None),audit=Broken())
    assert (await registry.execute({'id':'p','name':'query_product','args':{'product_id':'0001'}})).payload['ok']
    audit=AuditCollector();registry=build_registry(None,ToolContext(1,'alice'),Settings(_env_file=None),audit=audit)
    assert (await registry.execute({'id':'unknown','name':'missing','args':{}})).payload['error']['code']=='unknown_tool'
    assert len(audit.records)==1 and audit.records[0].status=='失败'


@pytest.mark.anyio
@pytest.mark.parametrize('transport_error', [httpx.UnsupportedProtocol, httpx.LocalProtocolError])
async def test_invalid_transport_configuration_is_not_retried(transport_error):
    audit = AuditCollector()
    attempts = []

    @tool
    async def probe():
        """Simulate a permanent transport configuration error."""
        attempts.append(1)
        raise ExceptionGroup('MCP transport', [transport_error('invalid transport')])

    registry = build_registry(None, ToolContext(1, 'alice'), Settings(_env_file=None), audit=audit)
    registry.register(probe, retry_safe=True)
    result = await registry.execute({'id': 'invalid-transport', 'name': 'probe', 'args': {}})

    assert result.payload['error']['code'] == 'tool_execution_failed'
    assert attempts == [1]
    assert len(audit.records) == 1 and audit.records[0].retry_count == 0


@pytest.mark.anyio
async def test_mcp_client_reported_timeout_keeps_timeout_status_after_retry():
    audit=AuditCollector();attempts=[]
    @tool
    async def transport_timeout():
        """Simulate an SDK read timeout before the outer deadline."""
        attempts.append(1)
        raise ExceptionGroup('MCP transport',[httpx.ReadTimeout('controlled read timeout')])
    registry=build_registry(None,ToolContext(1,'alice'),Settings(_env_file=None),audit=audit)
    registry.register(transport_timeout,retry_safe=True)
    result=await registry.execute({'id':'sdk-timeout','name':'transport_timeout','args':{}})
    assert result.payload['error']['code']=='tool_timeout' and attempts==[1,1]
    assert audit.records[0].status=='超时' and audit.records[0].retry_count==1
