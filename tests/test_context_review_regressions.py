from dataclasses import replace
from functools import partial
from hashlib import sha256
import json
from pathlib import Path
import subprocess

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage,HumanMessage

from retailq.conversation_context.contracts import ContextSnapshot,ContextTurn,SummaryBatch,SummaryResult
from retailq.conversation_context.history import HistoryLoader
from retailq.conversation_context.projection import project_layers
from retailq.conversation_context.repository import ContextRepository
from retailq.conversation_context.tokens import TokenEstimator,calculate_budget
from retailq.config import Settings
from retailq.models import Conversation,Message
from retailq.repositories import ChatRepository
from retailq.schemas import ChatRequest
from retailq.workflow.repository import WorkflowRepository


@pytest.mark.parametrize('legacy',[False,True])
def test_dangling_tool_request_is_only_repaired_in_model_projection(test_database,legacy):
    repo=WorkflowRepository(test_database)
    first=repo.start_turn(ChatRequest(user_id='review-owner',message='订单1001物流'))
    selection=AIMessage('',tool_calls=[{'id':'unconfirmed','name':'query_logistics','args':{'order_id':'1001'}}])
    if legacy:
        with test_database.sessions.begin() as session:
            session.add(Message(conversation_id=first.conversation_id,role='assistant',content=None,
                tool_calls=[{'id':'unconfirmed','type':'function','function':{'name':'query_logistics','arguments':'{"order_id":"1001"}'}}]))
    else:repo.record_tool_request(first,selection)
    repo.mark_terminal(first,'interrupted')
    current=repo.start_turn(ChatRequest(user_id='review-owner',conversation_id=first.conversation_id,message='接着说'))
    history=HistoryLoader(repo,ChatRepository(test_database)).load(first.conversation_id,'review-owner')
    raw=next(m for m in history[0].messages if m.type=='ai')
    assert raw.tool_calls[0]['id']=='unconfirmed'
    estimator=TokenEstimator(Settings(_env_file=None));budget=calculate_budget(estimator.settings,static_prefix_tokens=0)
    for l1 in (first.user_message_id,current.user_message_id):
        snapshot=ContextSnapshot(first.conversation_id,'review-owner',None,l1,(),history)
        projection=project_layers(snapshot,budget,current=(HumanMessage('接着说',id=f'message:{current.user_message_id}'),),estimator=estimator)
        sent=[*projection.layer1_messages,*projection.layer2_messages]
        assert not any(getattr(m,'tool_calls',[]) for m in sent)
        assert any('结果未确认' in m.content for m in sent)
        assert raw.tool_calls[0]['id']=='unconfirmed'  # full audit/history is unchanged


def test_action_event_keeps_receipt_while_bound_turn_waits_in_layer2():
    event={'event_id':'a'*100,'action_id':'b'*32,'payload':{'status':'completed','result':{'ticket_no':'T-LATE-001','status':'待处理'}}}
    message=AIMessage('已核查的用户动作事实：'+json.dumps(event,ensure_ascii=False),id='event:stable',additional_kwargs={'context_action_event':True})
    turn=ContextTurn('bound',1,2,(HumanMessage('工单状态',id='message:1'),message,AIMessage('见已核查回执',id='message:2')),'completed')
    estimator=TokenEstimator(Settings(_env_file=None));budget=calculate_budget(estimator.settings,static_prefix_tokens=0)
    snapshot=ContextSnapshot(1,'owner',None,3,(),(turn,))
    projection=project_layers(snapshot,budget,current=(HumanMessage('现在呢',id='message:3'),),estimator=estimator)
    text='\n'.join(m.content for m in projection.layer2_messages)
    assert 'T-LATE-001' in text and 'completed' in text and event['action_id'] in text
    assert projection.summary_batch is None


def test_legacy_disconnected_user_can_be_demoted_and_covered(test_database):
    with test_database.sessions.begin() as session:
        c=Conversation(user_id='review-owner');session.add(c);session.flush();cid=c.id
        first=Message(conversation_id=cid,role='user',content='订单001001物流没查完');session.add(first);session.flush();uid=first.id
        second=Message(conversation_id=cid,role='user',content='另一个问题');session.add(second);session.flush();next_id=second.id
        session.add(Message(conversation_id=cid,role='assistant',content='已回答'))
    repository=ContextRepository(test_database)
    assert repository.advance_layer1(cid,'review-owner',expected_from=None,new_from=next_id)
    batch=SummaryBatch('legacy-orphan',cid,'review-owner',None,uid,uid,next_id,(HumanMessage('订单001001物流没查完'),),(),20)
    assert repository.append_summary(batch,SummaryResult('订单001001物流未解决。',20,10)).upto_msg_id==uid


def test_context_ddl_checkout_bytes_survive_windows_autocrlf(tmp_path):
    from scripts.migrate_context import DDL_SHA256
    result=subprocess.run(['git','-c','core.autocrlf=true','checkout-index','--prefix='+tmp_path.as_posix()+'/',
        '--','db/init/07-context.sql'],capture_output=True,text=True,check=True)
    assert sha256((tmp_path/'db/init/07-context.sql').read_bytes()).hexdigest()==DDL_SHA256


@pytest.mark.anyio
async def test_incomplete_checkpoint_raw_tool_kwargs_are_not_reserialized():
    from retailq.conversation_context.projection import model_history_messages
    from retailq.gateway import OpenAIModelGateway
    from tests.support.servers import run_server
    from tests.support.upstream import ControlledUpstream
    from tests.test_gateway import settings_for
    raw={'id':'pending','type':'function','function':{'name':'query_order','arguments':'{"order_id":"1001"}'}}
    original=AIMessage('',tool_calls=[{'id':'pending','name':'query_order','args':{'order_id':'1001'}}],additional_kwargs={'tool_calls':[raw]})
    repaired=model_history_messages((original,))
    peer=ControlledUpstream()
    with run_server(peer.app) as url:
        gateway=OpenAIModelGateway(settings_for(url))
        try:
            [chunk async for chunk in gateway.stream([HumanMessage('旧问题'),*repaired,HumanMessage('继续')])]
            assert not peer.requests[-1][0]['messages'][1].get('tool_calls')
            assert original.additional_kwargs['tool_calls']==[raw]
        finally:await gateway.aclose()


def test_v7_gap_recovery_inserts_earlier_audit_before_known_final(test_database,tmp_path):
    from retailq.app import create_app
    from retailq.workflow.graph import build_graph
    from tests.support.database import chat_settings
    from tests.support.servers import run_server
    from tests.support.workflow_upstream import WorkflowUpstream
    from tests.test_chat_api import parse_sse
    peer=WorkflowUpstream('zero');peer.intent='闲聊'
    with run_server(peer.app) as url,TestClient(create_app(chat_settings(url,workflow_checkpoint_path=str(tmp_path/'gap.sqlite')))) as client:
        runtime=client.app.state.chat_service.runtime;repo=runtime.repository
        first=repo.start_turn(ChatRequest(user_id='review-owner',message='订单1001'))
        repo.record_tool_request(first,AIMessage('',tool_calls=[{'id':'earlier','name':'query_order','args':{'order_id':'1001'}}]))
        repo.record_tool_result(first,'earlier',{'ok':True,'data':{'order_id':'1001'}})
        final=repo.finalize(first,{'user_id':'review-owner','answer':'原始完整答复','status':'completed','actions':[]})
        graph=build_graph(None,None,None,None,runtime.saver);config=runtime.config_for(first.conversation_id)
        known=AIMessage('原始完整答复',id=f'message:{final.message_id}',additional_kwargs={'original_metadata':'keep'})
        client.portal.call(partial(graph.aupdate_state,config,{'context_schema_version':7,'status':'completed',
            'turn_id':first.turn_id,'messages':[HumanMessage('订单1001',id=f'message:{first.user_message_id}'),known]},as_node='log'))
        for question in ('继续','再继续'):
            result=dict(parse_sse(client.post('/api/chat/stream',json={'user_id':'review-owner','conversation_id':first.conversation_id,'message':question}).text))
            assert 'done' in result
        messages=client.portal.call(runtime.snapshot,first.conversation_id).values['messages']
        assert [m.id for m in messages[:4]]==[f'message:{first.user_message_id}',f'turn:{first.turn_id}:call:earlier',
            f'turn:{first.turn_id}:result:earlier',f'message:{final.message_id}']
        assert messages[3].additional_kwargs['original_metadata']=='keep'
        assert len({m.id for m in messages})==len(messages)
