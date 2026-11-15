from fastapi.testclient import TestClient

from retailq.app import create_app
from tests.support.database import chat_settings
from tests.support.servers import run_server
from tests.support.workflow_upstream import WorkflowUpstream
from tests.test_chat_api import parse_sse


def test_original_messages_and_tool_pairs_survive_real_checkpoint_reopen(test_database,tmp_path):
    peer = WorkflowUpstream('one')
    peer.resolved = '订单1001物流到哪里了'
    with run_server(peer.app) as url:
        settings = chat_settings(url,workflow_checkpoint_path=str(tmp_path/'full.sqlite'))
        with TestClient(create_app(settings)) as client:
            events = dict(parse_sse(client.post('/api/chat/stream',json={'user_id':'full-owner','message':'查订单1001呀'}).text))
            assert 'done' in events and 'error' not in events
            cid = events['meta']['conversation_id']
            snapshot = client.portal.call(client.app.state.chat_service.runtime.snapshot,cid)
            assert [m.type for m in snapshot.values['messages']] == ['human','ai','tool','ai']
            assert snapshot.values['messages'][0].content == '查订单1001呀'
            assert snapshot.values['messages'][0].id.startswith('message:')
            call_id=snapshot.values['messages'][1].tool_calls[0]['id']
            assert snapshot.values['messages'][1].id.endswith(':call:'+call_id)
            assert snapshot.values['messages'][2].id.endswith(':result:'+call_id)
        peer.intent='闲聊';peer.resolved=None
        with TestClient(create_app(settings)) as client:
            assert 'done' in dict(parse_sse(client.post('/api/chat/stream',json={
                'user_id':'full-owner','conversation_id':cid,'message':'谢谢'}).text))
            snapshot = client.portal.call(client.app.state.chat_service.runtime.snapshot,cid)
            messages = snapshot.values['messages']
            assert [m.type for m in messages] == ['human','ai','tool','ai','human','ai']
            assert [m.content for m in messages if m.type=='human'] == ['查订单1001呀','谢谢']
            assert len({m.id for m in messages}) == 6
            assert snapshot.values['context_schema_version'] == 7


def test_history_loader_retains_orphan_user_without_hiding_later_answer(test_database):
    from retailq.conversation_context.history import HistoryLoader,recover_messages
    from retailq.repositories import ChatRepository
    from retailq.schemas import ChatRequest
    from retailq.workflow.repository import WorkflowRepository
    repository = WorkflowRepository(test_database)
    first = repository.start_turn(ChatRequest(user_id='full-owner',message='原始未完成问题'))
    repository.mark_terminal(first,'interrupted','synthetic-process-exit')
    second = repository.start_turn(ChatRequest(user_id='full-owner',conversation_id=first.conversation_id,message='后续问题'))
    repository.finalize(second,{'user_id':'full-owner','answer':'后续答复','status':'completed','actions':[]})
    history = HistoryLoader(repository,ChatRepository(test_database)).load(first.conversation_id,'full-owner')
    assert history[0].final_message_id is None
    assert [m.content for m in recover_messages(history)] == ['原始未完成问题','后续问题','后续答复']
