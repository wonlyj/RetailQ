from functools import partial

from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage,HumanMessage,SystemMessage

from retailq.app import create_app
from retailq.schemas import ChatRequest
from retailq.workflow.graph import build_graph
from tests.support.database import chat_settings
from tests.support.servers import run_server
from tests.support.workflow_upstream import WorkflowUpstream
from tests.test_chat_api import parse_sse


def test_legacy_compact_checkpoint_is_rebuilt_once_from_persistent_originals(test_database,tmp_path):
    peer = WorkflowUpstream('zero');peer.intent='闲聊'
    with run_server(peer.app) as url, TestClient(create_app(chat_settings(url,workflow_checkpoint_path=str(tmp_path/'legacy.sqlite')))) as client:
        service = client.app.state.chat_service
        repository = service.workflow_repository
        first = repository.start_turn(ChatRequest(user_id='upgrade-owner',message='最初订单1001的诉求'))
        repository.finalize(first,{'user_id':'upgrade-owner','answer':'原始最早答复','status':'completed','actions':[]})
        second = repository.start_turn(ChatRequest(user_id='upgrade-owner',conversation_id=first.conversation_id,message='后来的问题'))
        repository.finalize(second,{'user_id':'upgrade-owner','answer':'后来的原始答复','status':'completed','actions':[]})
        graph = build_graph(None,None,None,None,service.runtime.saver)
        config = service.runtime.config_for(first.conversation_id)
        client.portal.call(partial(graph.aupdate_state,config,{
            'turn_id':second.turn_id,'conversation_id':first.conversation_id,'user_id':'upgrade-owner',
            'messages':[SystemMessage(content='旧人设'),HumanMessage(content='后来的问题'),AIMessage(content='后来的原始答复')],
            'status':'completed','router_version':6},as_node='log'))
        for text in ('继续聊','再继续聊'):
            response = client.post('/api/chat/stream',json={'user_id':'upgrade-owner','conversation_id':first.conversation_id,'message':text})
            assert 'done' in dict(parse_sse(response.text))
        values = client.portal.call(service.runtime.snapshot,first.conversation_id).values
        assert [m.content for m in values['messages'] if m.type=='human'] == ['最初订单1001的诉求','后来的问题','继续聊','再继续聊']
        assert len(values['messages']) == 8
        assert all(m.type!='system' and m.id.startswith('message:') for m in values['messages'])
