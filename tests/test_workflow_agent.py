import pytest
from langchain_core.messages import HumanMessage, SystemMessage
from retailq.config import Settings
from retailq.gateway import OpenAIModelGateway
from retailq.tools.runtime import ToolContext, build_registry
from tests.support.servers import run_server
from tests.support.workflow_upstream import WorkflowUpstream

pytestmark = pytest.mark.anyio


async def test_bare_demo_explains_serial_tool_steps_to_the_model(monkeypatch):
    from argparse import Namespace
    from scripts import demo_agent_loop
    async def capture(state,steps):
        assert '单步只调用一个' in state['messages'][0].content
        return {'status':'completed','agent':{'step':0,'model_calls':0},'finish_reason':'stop'}
    monkeypatch.setattr(demo_agent_loop,'run_bare_agent',capture)
    assert await demo_agent_loop.run(Namespace(mode='controlled',question='先查订单再查物流'))==0


async def test_controlled_demo_uses_updated_gateway_protocol_without_network():
    from argparse import Namespace
    from scripts.demo_agent_loop import run
    assert await run(Namespace(mode='controlled',question='查询演示订单1001及物流'))==0


@pytest.mark.parametrize('stage',['decide','answer'])
async def test_long_previous_refund_turn_cannot_block_current_logistics_receipt(stage):
    from types import SimpleNamespace
    from langchain_core.messages import AIMessage,ToolMessage
    from retailq.workflow.agent import AgentSteps
    from retailq.workflow.contracts import AgentDecision
    current='订单1001的物流在哪里'
    pair=[AIMessage(content='',tool_calls=[{'id':'now','name':'query_logistics','args':{'order_id':'1001'}}]),
          ToolMessage(content='{"ok":true,"data":{"order_id":"1001","status":"已签收"}}',tool_call_id='now')]
    captured=[]
    class Gateway:
        async def decide_agent(self,messages,*args,**kwargs):
            captured.extend(messages);return AgentDecision(AIMessage(content='{"actions":[]}'),())
        async def stream_answer(self,messages,**kwargs):
            captured.extend(messages);yield SimpleNamespace(text='本轮物流为已签收。',finish_reason='stop',usage=None)
    settings=Settings(_env_file=None,context_window_tokens=18000)
    steps=AgentSteps(Gateway(),build_registry(None,ToolContext(1,'alice'),settings),settings,lambda e:None)
    state={'route':'business','raw_question':'还是先查刚才那单物流吧','resolved_question':current,
           'messages':[SystemMessage(content='保留的系统规则'),HumanMessage(content='上一轮退款问题'),
                       AIMessage(content='过去的退款政策长答复'*1000),HumanMessage(content=current),*pair],
           'agent':{'step':1}}
    patch=await getattr(steps,stage)(state)
    assert patch['status']==('answer' if stage=='decide' else 'completed')
    assert captured[0].content=='保留的系统规则'
    assert any(m.type=='human' and m.content==current for m in captured)
    assert [m for m in captured if m.type in ('ai','tool')][-2:]==pair
    assert all(len(m.content)<100 for m in captured if m.type=='ai' and not m.tool_calls)
    assert len(state['messages'][2].content)>1000


async def test_final_answer_receives_exact_decided_button_availability():
    peer=WorkflowUpstream('zero',bad_actions='{"actions":[]}')
    state,_=await run_case(peer)
    assert state['actions']==[]
    assert '本轮实际可用按钮：[]' in peer.requests[-1]['messages'][-1]['content']


async def test_user_visible_button_context_uses_the_frontend_chinese_labels():
    peer=WorkflowUpstream('zero',bad_actions='{"actions":["handoff","ticket"]}')
    state,_=await run_case(peer)
    assert state['actions']==['handoff','ticket']
    import json
    block=next(m['content'] for m in peer.requests[-1]['messages'] if (m.get('content') or '').startswith('[context_data]'))
    instruction=json.loads(block.split('\n',1)[1])['runtime']['instruction']
    assert '本轮实际可用按钮：["转人工","建工单"]' in instruction


async def run_case(peer, *, deadline=None, **overrides):
    from retailq.workflow.agent import AgentSteps, run_bare_agent
    with run_server(peer.app) as url:
        settings = Settings(_env_file=None, openai_base_url=url, openai_api_key='test',
                            openai_model='test', **overrides)
        gateway = OpenAIModelGateway(settings)
        events = []
        from retailq.tools.mcp import ToolSystem
        context=ToolContext(1,'alice')
        registry = build_registry(None, context, settings,snapshot=await ToolSystem(settings).discover(context))
        state = {'messages':[SystemMessage(content='Use tools, then output {"actions":[]}.'),
                             HumanMessage(content='先查订单1001，再查物流，两个都需要。')],
                 'raw_question':'先查订单1001，再查物流，两个都需要。'}
        try:
            result = await run_bare_agent(state, AgentSteps(gateway, registry, settings, events.append,deadline=deadline))
            return result, events
        finally:
            await gateway.aclose()


@pytest.mark.parametrize('scenario,names,calls', [('zero',[],2),('one',['query_logistics'],3),
    ('two',['query_order','query_logistics'],4)])
async def test_bare_agent_executes_until_tool_results_allow_convergence(scenario,names,calls):
    peer = WorkflowUpstream(scenario)
    state, events = await run_case(peer)
    assert [e.data['name'] for e in events if e.event=='tool_status' and e.data['status']=='completed'] == names
    assert state['agent']['model_calls'] == calls
    assert ''.join(e.data['text'] for e in events if e.event=='token') == '订单1001：以下为演示数据。'
    assert state['finish_reason'] == 'stop' and state['actions'] == []
    assert all(t['function']['name']!='query_faq'
               for body in peer.requests for t in body.get('tools',[]))
    assert len([e for e in events if e.event=='token']) == 2


@pytest.mark.parametrize('scenario', ['create_ticket','query_faq','parallel'])
async def test_unsafe_requests_never_execute(scenario):
    from retailq.errors import ServiceError
    if scenario=='parallel':
        with pytest.raises(ServiceError) as error:
            await run_case(WorkflowUpstream(scenario))
        assert error.value.code=='multiple_tool_calls'
    else:
        state,events=await run_case(WorkflowUpstream(scenario))
        assert any(e.data.get('status')=='failed' for e in events if e.event=='tool_status')
        assert not any(e.data.get('status')=='completed' for e in events if e.event=='tool_status')


@pytest.mark.parametrize('payload',['{"actions":["delete"]}', '{"actions":["ticket","ticket"]}',
    '{"actions":[],"answer":"hello"}', '{"actions":[],"actions":["ticket"]}', 'not json'])
async def test_invalid_control_json_cannot_create_actions(payload):
    from retailq.errors import ServiceError
    with pytest.raises(ServiceError) as error:
        await run_case(WorkflowUpstream('zero',bad_actions=payload))
    assert error.value.code == 'agent_control_invalid'


async def test_repeated_identical_tool_request_stops_without_unbounded_calls():
    peer = WorkflowUpstream('repeat')
    state, events = await run_case(peer)
    assert state['status'] == 'limited' and state['agent']['step'] == 1
    assert len(peer.requests) == 2
    assert '上限' in state['answer'] or '重复' in state['answer']


@pytest.mark.parametrize('limit',[1,3])
async def test_tool_limit_still_allows_non_tool_decision_and_final_answer(limit):
    peer = WorkflowUpstream('three')
    state, events = await run_case(peer, workflow_max_tool_steps=limit)
    assert len(peer.requests)==limit+2 and state['status']=='completed'
    assert state['agent']['step']==limit
    assert peer.requests[-2]['tool_choice']==peer.requests[-1]['tool_choice']=='none'


async def test_exhausted_budget_never_contacts_upstream():
    peer = WorkflowUpstream('two')
    state, events = await run_case(peer, workflow_max_total_tokens=1)
    assert not peer.requests and state['status'] == 'limited'


async def test_length_stream_is_never_a_complete_answer():
    state, events = await run_case(WorkflowUpstream('zero',final_reason='length'))
    assert state['finish_reason'] == 'length' and state['status'] == 'interrupted'


async def test_model_call_limit_reserves_no_extra_final_generation():
    peer = WorkflowUpstream('zero')
    state, _ = await run_case(peer,workflow_max_model_calls=1)
    assert len(peer.requests) == 1 and state['status'] == 'limited'


async def test_elapsed_deadline_never_starts_a_model_call():
    peer = WorkflowUpstream('zero')
    state, _ = await run_case(peer,deadline=0)
    assert not peer.requests and state['status'] == 'limited'


async def test_decision_and_final_answer_are_explicitly_separate_model_phases():
    peer=WorkflowUpstream('zero');peer.require_decision_stage=True
    state,_=await run_case(peer)
    assert state['status']=='completed' and len(peer.requests)==2
    assert '[workflow_decision]' in peer.requests[0]['messages'][-1]['content']
    assert '[workflow_decision]' not in peer.requests[1]['messages'][-1]['content']


async def test_oversize_tool_result_is_bounded_while_original_pair_is_retained():
    from dataclasses import replace
    from langchain_core.tools import tool
    from retailq.tools.catalog import ToolCatalog
    from retailq.tools.mcp import ToolSystem
    from retailq.tools.schemas import OrderInput
    from retailq.workflow.agent import AgentSteps,run_bare_agent

    large_text = 'x' * 10000

    @tool(args_schema=OrderInput)
    async def query_order(order_id: str) -> dict:
        """Controlled oversized business response."""
        return {'order_id':order_id,'text':large_text}

    peer = WorkflowUpstream('two')
    with run_server(peer.app) as url:
        settings = Settings(_env_file=None,openai_base_url=url,openai_api_key='test',openai_model='test')
        context = ToolContext(1, 'alice')
        snapshot = await ToolSystem(settings).discover(context)
        catalog = ToolCatalog()
        for definition in snapshot.definitions:
            if definition.key.name == 'query_order':
                definition = replace(definition, bind=lambda repository, context: query_order)
            catalog.register(definition)
        registry = build_registry(None, context, settings, snapshot=catalog.snapshot())
        gateway = OpenAIModelGateway(settings)
        try:
            state = await run_bare_agent({'messages':[HumanMessage(content='订单1001')], 'raw_question':'订单1001'},
                AgentSteps(gateway,registry,settings,lambda event: None))
            assert state['status']=='completed' and len(peer.requests)==4
            original=next(m for m in state['messages'] if m.type=='tool' and m.name=='query_order')
            assert large_text in original.content
            assert original.tool_call_id in {c['id'] for m in state['messages'] if m.type=='ai' for c in m.tool_calls}
            bounded=next(m for m in peer.requests[1]['messages'] if m['role']=='tool')
            assert 'truncated' in bounded['content'] and len(bounded['content'])<2000
        finally: await gateway.aclose()
