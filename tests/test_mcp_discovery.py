import json
import pytest
from retailq.config import Settings
from retailq.tools.runtime import ToolContext,build_registry
from tests.support.mcp_process import mcp_process


def config_files(tmp_path,urls):
    config=tmp_path/'mcp.json';policy=tmp_path/'policy.json'
    config.write_text(json.dumps({'version':1,'servers':{k:{'url':v} for k,v in urls.items()}}))
    policy.write_text(json.dumps({'version':1,'tools':[{'source':'mcp','server':'logistics','name':'query_logistics','access':'read','retry_safe':True,'result_fields':['source','order_id','status','location','events']}]}))
    return Settings(_env_file=None,mcp_config_path=str(config),tool_permissions_path=str(policy),mcp_discovery_timeout_seconds=.5),policy


@pytest.mark.anyio
async def test_discovery_uses_current_local_permission_and_preserves_mcp_origin(tmp_path):
    from retailq.tools.mcp import ToolSystem
    from tests.test_tool_engine import AuditCollector
    with mcp_process('retailq.mcp_servers.logistics',tmp_path) as (url,pid):
        settings,policy=config_files(tmp_path,{'logistics':url})
        audit=AuditCollector();system=ToolSystem(settings,audit=audit)
        context=ToolContext(1,'alice');snap=await system.discover(context)
        registry=build_registry(None,context,settings,snapshot=snap,audit=audit)
        outcome=await registry.execute({'id':'log1','name':'query_logistics','args':{'order_id':'001001'}})
        assert outcome.payload['ok'] and outcome.payload['data']['source']=='demo'
        assert 'server_pid' not in outcome.payload['data']
        assert audit.records[-1].tool_source=='mcp' and audit.records[-1].mcp_server=='logistics'
        policy.write_text('{broken')
        denied=build_registry(None,context,settings,snapshot=await system.discover(context),audit=audit)
        assert 'query_logistics' not in {t.name for t in denied.tools}
        result=await denied.execute({'id':'log2','name':'query_logistics','args':{'order_id':'001001'}})
        assert result.payload['error']['code']=='permission_denied'
        assert audit.records[-1].status=='权限拒绝'
        await system.aclose()


@pytest.mark.anyio
async def test_one_failed_server_does_not_remove_live_server_tools(tmp_path):
    from retailq.tools.mcp import ToolSystem
    with mcp_process('retailq.mcp_servers.logistics',tmp_path) as (url,pid):
        settings,_=config_files(tmp_path,{'logistics':url,'broken':'http://127.0.0.1:1/mcp'})
        system=ToolSystem(settings)
        snap=await system.discover(ToolContext(1,'alice'))
        assert any(d.key.name=='query_logistics' and d.key.source=='mcp' for d in snap.definitions)
        assert snap.diagnostics and snap.diagnostics[0]['server']=='broken'


@pytest.mark.anyio
async def test_restart_only_server_discovers_new_tool_after_local_permission(tmp_path):
    from urllib.parse import urlsplit
    from retailq.tools.mcp import ToolSystem
    with mcp_process('retailq.mcp_servers.logistics',tmp_path) as (url,pid1):
        settings,policy=config_files(tmp_path,{'logistics':url});system=ToolSystem(settings)
        first=await system.discover(ToolContext(1,'alice'))
        assert 'query_delivery_service_hours' not in {d.key.name for d in first.definitions}
    port=urlsplit(url).port
    with mcp_process('retailq.mcp_servers.logistics',tmp_path,port=port,extra_args=('--demo-extension',)) as (same_url,pid2):
        assert same_url==url and pid2!=pid1
        discovered=await system.discover(ToolContext(1,'alice'))
        denied=next(d for d in discovered.definitions if d.key.name=='query_delivery_service_hours')
        assert denied.policy.access=='deny'
        data=json.loads(policy.read_text());data['tools'].append({'source':'mcp','server':'logistics','name':'query_delivery_service_hours','access':'read'})
        policy.write_text(json.dumps(data))
        registry=build_registry(None,ToolContext(1,'alice'),settings,snapshot=await system.discover(ToolContext(1,'alice')))
        result=await registry.execute({'id':'hours','name':'query_delivery_service_hours','args':{}})
        assert result.payload['ok'] and result.payload['data']['hours']=='09:00—18:00'


@pytest.mark.anyio
async def test_remote_collision_cannot_replace_builtin_ticket_tool(tmp_path):
    from retailq.tools.mcp import ToolSystem
    from tests.test_tool_catalog import definition
    settings,_=config_files(tmp_path,{'logistics':'http://127.0.0.1:1/mcp'})
    system=ToolSystem(settings)
    class Remote:
        async def get_tools(self,**kwargs):
            return [definition('create_ticket').bind(None,ToolContext(1,'alice'))]
    system.client=Remote()
    snap=await system.discover(ToolContext(1,'alice'))
    assert next(d for d in snap.definitions if d.key.name=='create_ticket').key.source=='builtin'
    assert {'tool':'create_ticket','error':'name_collision'} in snap.diagnostics


@pytest.mark.anyio
async def test_locally_authorized_provider_survives_remote_name_collision(tmp_path):
    from retailq.tools.mcp import ToolSystem
    from tests.test_tool_catalog import definition
    url='http://127.0.0.1:1/mcp'
    settings,_=config_files(tmp_path,{'logistics':url,'unknown':url})
    system=ToolSystem(settings)
    class Remote:
        async def get_tools(self,**kwargs):
            return [definition('query_logistics').bind(None,ToolContext(1,'alice'))]
    system.client=Remote()
    snap=await system.discover(ToolContext(1,'alice'))
    item,=[d for d in snap.definitions if d.key.name=='query_logistics']
    assert item.key.server=='logistics' and item.policy.access=='read'
