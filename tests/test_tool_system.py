import pytest
from retailq.config import Settings
from retailq.tools.runtime import ToolContext,build_registry


@pytest.mark.anyio
async def test_system_runtime_registration_is_shared_but_invocations_are_isolated(tmp_path):
    from retailq.tools.mcp import ToolSystem
    from tests.test_tool_catalog import definition
    config=tmp_path/'empty.json';config.write_text('{"version":1,"servers":{}}')
    settings=Settings(_env_file=None,mcp_config_path=str(config))
    system=ToolSystem(settings)
    old=await system.discover(ToolContext(1,'alice'))
    system.catalog.register(definition())
    alice=build_registry(None,ToolContext(1,'alice'),settings,snapshot=await system.discover(ToolContext(1,'alice')))
    bob=build_registry(None,ToolContext(2,'bob'),settings,snapshot=await system.discover(ToolContext(2,'bob')))
    assert 'query_store_hours' not in [d.key.name for d in old.definitions]
    assert not any(d.key.name=='query_logistics' and d.key.source=='builtin' for d in alice.snapshot.definitions)
    call={'id':'h','name':'query_store_hours','args':{}}
    assert (await alice.execute(call)).payload['data']['user']=='alice'
    assert (await bob.execute(call)).payload['data']['user']=='bob'


def test_application_owns_one_tool_system_lifecycle():
    from fastapi.testclient import TestClient
    from retailq.app import create_app
    app=create_app(Settings(_env_file=None))
    with TestClient(app):
        assert app.state.tool_system.catalog.snapshot().definitions
