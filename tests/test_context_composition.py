from dataclasses import replace

from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage,HumanMessage,ToolMessage

from retailq.app import create_app
from retailq.config import Settings
from retailq.conversation_context.tokens import TokenEstimator,calculate_budget
from retailq.conversation_context.contracts import ContextSnapshot,SummarySegment
from tests.support.database import chat_settings
from tests.support.servers import run_server
from tests.support.workflow_upstream import WorkflowUpstream
from tests.test_chat_api import parse_sse
from tests.test_context_layers import make_turn


def test_actual_main_prefix_and_tool_definitions_stay_fixed_across_stages(test_database,tmp_path):
    peer=WorkflowUpstream('zero');peer.intent='订单'
    with run_server(peer.app) as url,TestClient(create_app(chat_settings(url,workflow_checkpoint_path=str(tmp_path/'prefix.sqlite')))) as client:
        result=dict(parse_sse(client.post('/api/chat/stream',json={'user_id':'prefix-owner','message':'订单1001状态'}).text))
        assert 'done' in result and 'error' not in result
    main=[b for b in peer.requests if b['messages'][0]['content'].startswith('[workflow_agent]')]
    assert len(main)==2
    assert [m for m in main[0]['messages'] if m['role']=='system']==[m for m in main[1]['messages'] if m['role']=='system']
    assert len([m for m in main[0]['messages'] if m['role']=='system'])==1
    assert main[0]['tools']==main[1]['tools']
    assert main[1]['tool_choice']=='none'


def test_combined_summaries_follow_current_question_and_keep_tool_graph_order():
    from retailq.conversation_context.composition import compose_invocation
    from retailq.conversation_context.projection import project_layers
    settings=Settings(_env_file=None)
    estimator=TokenEstimator(settings)
    summary=SummarySegment(1,1,2,'最初用户问订单1001物流，尚未解决。',100,40)
    snapshot=ContextSnapshot(1,'owner',2,21,(summary,),(make_turn(1),make_turn(2)))
    current=(HumanMessage('当前原话',id='message:31'),AIMessage('',tool_calls=[{'id':'now','name':'query_order','args':{'order_id':'1001'}}]),
             ToolMessage('{"ok":true,"data":{"order_id":"1001"}}',tool_call_id='now',name='query_order'))
    projection=project_layers(snapshot,calculate_budget(settings,static_prefix_tokens=0),current=current,estimator=estimator)
    invocation=compose_invocation(projection,stage='agent_decision',static_prompt='固定人设',raw_question='当前原话',resolved_question='订单1001物流',
        evidence={},dynamic_data={'stage':'decision'},current_messages=current,tool_schemas=(),estimator=estimator)
    messages=invocation.messages
    assert [m.type for m in messages].count('system')==1
    assert messages[-5].content=='订单1001物流'
    assert '最初用户问订单1001物流' in messages[-4].content
    assert messages[-3].tool_calls[0]['id']==messages[-2].tool_call_id=='now'
    assert messages[-1].type=='human' and '[workflow_decision]' in messages[-1].content
    assert '不要写最终答复' in messages[-1].content
    assert current[0].content=='当前原话'


def test_large_current_receipt_is_bounded_but_complete_history_is_unchanged():
    from retailq.conversation_context.composition import bound_tool_message
    estimator=TokenEstimator(Settings(_env_file=None))
    message=ToolMessage('{"ok":true,"data":{"order_id":"00123","source":"demo","notes":"'+'长'*4000+'"}}',tool_call_id='now',name='query_order')
    bounded=bound_tool_message(message,1200,estimator)
    assert estimator.messages([bounded])<=1200
    assert '00123' in bounded.content and 'demo' in bounded.content and 'truncated' in bounded.content
    assert len(message.content)>4000


def test_small_window_reports_context_budget_failure_without_hiding_health(test_database,tmp_path):
    peer=WorkflowUpstream('zero')
    with run_server(peer.app) as url,TestClient(create_app(chat_settings(url,context_window_tokens=8192,
            workflow_checkpoint_path=str(tmp_path/'small.sqlite')))) as client:
        response=client.post('/api/chat/stream',json={'message':'你好','user_id':'prefix-owner'})
        assert response.status_code==422 and response.json()['error']['code']=='context_budget_insufficient'
        assert client.get('/health').status_code==200
        assert peer.requests==[]
