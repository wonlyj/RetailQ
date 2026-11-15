import json
import pytest

from fastapi.testclient import TestClient

from retailq.app import create_app
from tests.support.database import chat_settings
from tests.support.servers import run_server
from tests.support.workflow_upstream import WorkflowUpstream
from tests.test_chat_api import parse_sse


def test_log_context_is_actual_http_body_and_idle_turn_has_history_log(test_database,tmp_path):
    from retailq.conversation_context.logging import configure_context_logging
    path=tmp_path/'context.log'
    peer=WorkflowUpstream('zero');peer.intent='订单'
    with run_server(peer.app) as url,TestClient(create_app(chat_settings(url,workflow_checkpoint_path=str(tmp_path/'logs.sqlite')))) as client:
        configure_context_logging(path)
        configure_context_logging(path)
        events=dict(parse_sse(client.post('/api/chat/stream',json={'user_id':'log-owner','message':'订单1001状态'}).text))
        assert 'done' in events
        peer.intent='闲聊'
        assert 'done' in dict(parse_sse(client.post('/api/chat/stream',json={
            'user_id':'log-owner','conversation_id':events['meta']['conversation_id'],'message':'谢谢'}).text))
    logs=[json.loads(line) for line in path.read_text(encoding='utf-8').splitlines()]
    model=[row for row in logs if row.get('event')=='model_ctx']
    history=[row for row in logs if row.get('event')=='history_ctx']
    main=[b for b in peer.requests if b['messages'][0]['content'].startswith('[workflow_agent]')]
    assert len(model)==len(main)==2
    assert len(history)==4
    assert len({row['snapshot_id'] for row in history[:2]})==1
    for row,body in zip(model,main,strict=True):
        assert row['messages']==body['messages']
        assert row['tools']==body['tools']
        assert row['window_message_count']==len(body['messages'])
    assert all(row['summaries']==[] for row in history)
    assert 'fixture-secret' not in path.read_text(encoding='utf-8')


@pytest.mark.anyio
async def test_final_http_body_guard_checks_serialized_content_before_send():
    import httpx
    from retailq.config import Settings
    from retailq.errors import ServiceError
    from retailq.conversation_context.contracts import InvocationContext
    from retailq.conversation_context.tokens import calculate_budget
    from retailq.conversation_context.logging import invocation_scope,capture_context_request
    from dataclasses import asdict
    settings=Settings(_env_file=None)
    budget=asdict(calculate_budget(settings,static_prefix_tokens=0))
    budget['window_tokens']=18000
    invocation=InvocationContext((),(),1,'agent_answer','synthetic',{'budget':budget})
    # Represents a transport adapter expanding content after composition.
    request=httpx.Request('POST','http://127.0.0.1/synthetic',json={'max_tokens':2000,
        'messages':[{'role':'user','content':'中'*11000}]})
    with invocation_scope(invocation,conversation_id=1,turn_id='synthetic',event='model_ctx'):
        with pytest.raises(ServiceError) as exc:
            await capture_context_request(request)
    assert exc.value.code=='input_budget_exceeded'


@pytest.mark.anyio
async def test_invalid_agent_control_has_raw_diagnostic_before_rejection(caplog):
    from unittest.mock import AsyncMock
    from langchain_core.messages import AIMessage
    from retailq.config import Settings
    from retailq.gateway import OpenAIModelGateway
    from retailq.errors import ServiceError
    gateway=OpenAIModelGateway(Settings(_env_file=None,openai_api_key='synthetic-secret',openai_model='test'))
    gateway.select_tool=AsyncMock(return_value=AIMessage(content='{"actions":["none"]}'))
    try:
        with caplog.at_level('INFO',logger='retailq.context'),pytest.raises(ServiceError):
            await gateway.decide_agent([],[],max_tokens=200)
        rows=[json.loads(r.message) for r in caplog.records if r.name=='retailq.context']
        assert rows[-1]['event']=='model_control_result'
        assert rows[-1]['content']=='{"actions":["none"]}'
        assert 'synthetic-secret' not in caplog.text
    finally:await gateway.aclose()


@pytest.mark.anyio
async def test_deepseek_intent_json_control_opts_out_of_reasoning_only_for_intent():
    from retailq.gateway import OpenAIModelGateway
    from tests.test_gateway import settings_for
    from tests.support.upstream import ControlledUpstream
    from langchain_core.messages import SystemMessage,HumanMessage
    peer=ControlledUpstream()
    with run_server(peer.app) as url:
        gateway=OpenAIModelGateway(settings_for(url))
        gateway.settings=gateway.settings.model_copy(update={'openai_base_url':'https://api.deepseek.com','openai_model':'deepseek-flash'})
        try:
            await gateway.classify_intent([SystemMessage('[workflow_intent] JSON'),HumanMessage('订单1001')],max_tokens=256)
            assert peer.requests[-1][0].get('thinking')=={'type':'disabled'}
            await gateway.resolve_query([SystemMessage('[workflow_resolve] JSON'),HumanMessage('订单1001')],max_tokens=256)
            assert 'thinking' not in peer.requests[-1][0]
        finally:await gateway.aclose()
