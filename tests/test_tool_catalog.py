from dataclasses import replace

import pytest
from langchain_core.tools import tool


def definition(name='query_store_hours'):
    from retailq.tools.contracts import ToolDefinition, ToolKey, ToolPolicy
    def bind(repository, context):
        @tool(name, args_schema={'type':'object','properties':{}})
        async def hours() -> dict:
            """查询门店营业时间。"""
            return {'hours':'09:00—18:00','user':context.user_id}
        return hours
    return ToolDefinition(ToolKey('builtin',name), '查询门店营业时间。',
                          {'type':'object','properties':{}},bind,ToolPolicy('read'))


def test_runtime_registration_preserves_old_snapshot_and_rejects_collision():
    from retailq.tools.catalog import ToolCatalog
    catalog=ToolCatalog();old=catalog.snapshot();entry=definition()
    catalog.register(entry)
    assert old.definitions == ()
    assert [d.key.name for d in catalog.snapshot().definitions] == ['query_store_hours']
    with pytest.raises(ValueError):catalog.register(entry)
    entry.input_schema['properties']['forged']={'type':'string'}
    assert catalog.snapshot().definitions[0].input_schema['properties'] == {}
    copied=catalog.snapshot();copied.definitions[0].input_schema['properties']['x']={}
    assert catalog.snapshot().definitions[0].input_schema['properties'] == {}


@pytest.mark.anyio
async def test_scanned_plugins_bind_distinct_user_context_and_new_registration():
    from retailq.tools.catalog import ToolCatalog,scan_builtin_plugins
    from retailq.tools.runtime import ToolContext,build_registry
    from retailq.config import Settings
    catalog=ToolCatalog();scan_builtin_plugins(catalog);catalog.register(definition())
    settings=Settings(_env_file=None)
    alice=build_registry(None,ToolContext(1,'alice'),settings,snapshot=catalog.snapshot())
    bob=build_registry(None,ToolContext(2,'bob'),settings,snapshot=catalog.snapshot())
    call={'id':'hours','name':'query_store_hours','args':{}}
    assert (await alice.execute(call)).payload['data']['user']=='alice'
    assert (await bob.execute(call)).payload['data']['user']=='bob'
    assert {'query_order','query_faq','create_ticket'} <= {t.name for t in alice.tools}


def test_invalid_definition_does_not_enter_directory():
    from retailq.tools.catalog import ToolCatalog
    for entry in (replace(definition(),description=''),
                  replace(definition(),input_schema={'type':'made_up'}),
                  replace(definition(),input_schema={'$ref':'https://example.com/schema'})):
        with pytest.raises(ValueError):ToolCatalog().register(entry)
