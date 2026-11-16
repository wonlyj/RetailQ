import pytest
from langchain_core.messages import AIMessage,HumanMessage
from retailq.config import Settings
from retailq.tools.runtime import ToolContext,build_registry
from retailq.workflow.contracts import AgentDecision
from tests.test_tool_catalog import definition


@pytest.mark.anyio
async def test_new_registered_tool_is_exposed_and_executed_by_agent():
    from retailq.tools.catalog import ToolCatalog,scan_builtin_plugins
    from retailq.workflow.agent import AgentSteps
    catalog=ToolCatalog();scan_builtin_plugins(catalog);catalog.register(definition())
    settings=Settings(_env_file=None)
    registry=build_registry(None,ToolContext(1,'alice'),settings,snapshot=catalog.snapshot())
    seen=[]
    class Gateway:
        async def decide_agent(self,messages,tools,**kwargs):
            seen.extend(t.name for t in tools)
            return AgentDecision(AIMessage(content='',tool_calls=[{'id':'hours','name':'query_store_hours','args':{}}]),())
    steps=AgentSteps(Gateway(),registry,settings,lambda e:None)
    state={'route':'business','raw_question':'门店几点开门','messages':[HumanMessage('门店几点开门')]}
    state.update(await steps.decide(state));state.update(await steps.execute(state))
    assert 'query_store_hours' in seen
    assert '09:00—18:00' in state['messages'][-1].content


@pytest.mark.anyio
async def test_runtime_registration_demo_uses_main_agent_and_engine():
    from argparse import Namespace
    from scripts.demo_tool_registration import run
    result=await run(Namespace(mode='controlled',question='门店几点开门'))
    assert result['status']=='completed' and result['steps']==1
    assert result['registered']=='query_store_hours'
