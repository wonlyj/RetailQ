import pytest
from fastapi.testclient import TestClient
from retailq.app import create_app
from tests.support.database import chat_settings
from tests.support.servers import run_server
from tests.support.ticket_upstream import TicketUpstream
from tests.test_chat_api import parse_sse


@pytest.mark.mysql
def test_ticket_preview_rejects_cross_user_stale_or_edited_confirmation(test_database,tmp_path):
    with run_server(TicketUpstream('zero').app) as url,TestClient(create_app(chat_settings(url,workflow_checkpoint_path=str(tmp_path/'auth.sqlite')))) as client:
        frames=dict(parse_sse(client.post('/api/chat/stream',json={'user_id':'ticket-owner',
            'message':'订单1001物流延迟，帮我建个工单'}).text))
        card=frames['ticket_preview'];cid=card['conversation_id'];turn=card['turn_id']
        path=f'/api/conversations/{cid}/turns/{turn}/resume'
        body={'user_id':'ticket-owner','interrupt_id':card['interrupt_id'],'request_key':'b'*32,'confirm':True}
        assert client.post(path,json={**body,'user_id':'other'}).status_code==404
        assert client.post(path,json={**body,'interrupt_id':'expired'}).status_code==409
        assert client.post(path,json={**body,'description':'伪造'}).status_code==422
        assert client.post(path,json={**body,'confirmed':True}).status_code==422
        assert client.post(path,json={**body,'order_id':'1001'}).status_code in (409,422)
        pending=client.get(f'/api/conversations/{cid}/pending?user_id=ticket-owner').json()['pending']
        assert pending['kind']=='ticket_preview' and pending['interrupt_id']==card['interrupt_id']


@pytest.mark.mysql
def test_committed_ticket_recovers_after_reply_failure_and_application_restart(test_database,tmp_path,monkeypatch):
    from sqlalchemy import select,func
    from retailq.models import Ticket
    peer=TicketUpstream('zero')
    with run_server(peer.app) as url:
        settings=chat_settings(url,workflow_checkpoint_path=str(tmp_path/'restart.sqlite'))
        with TestClient(create_app(settings)) as client:
            frames=dict(parse_sse(client.post('/api/chat/stream',json={'user_id':'ticket-owner',
                'message':'订单1001物流延迟，帮我建个工单'}).text))
            card=frames['ticket_preview'];cid=card['conversation_id'];turn=card['turn_id']
            endpoint=f'/api/conversations/{cid}/turns/{turn}/resume'
            body={'user_id':'ticket-owner','interrupt_id':card['interrupt_id'],'request_key':'c'*32,'confirm':True}
            repository=client.app.state.chat_service.workflow_repository
            def fail_after_commit(*args,**kwargs):raise OSError('simulated reply failure after ticket commit')
            monkeypatch.setattr(repository,'record_tool_result',fail_after_commit)
            failed=dict(parse_sse(client.post(endpoint,json=body).text))
            assert 'error' in failed
            with test_database.sessions() as s:
                tickets=s.scalars(select(Ticket).where(Ticket.conversation_id==cid)).all()
                assert len(tickets)==1
                number=tickets[0].ticket_no
        with TestClient(create_app(settings)) as restarted:
            response=restarted.post(endpoint,json=body)
            assert response.status_code==200
            assert 'done' in dict(parse_sse(response.text)) and number in response.text
            assert restarted.get(f'/api/conversations/{cid}/pending?user_id=ticket-owner').json()=={'pending':None}
            with test_database.sessions() as s:
                assert s.scalar(select(func.count()).select_from(Ticket).where(Ticket.conversation_id==cid))==1


@pytest.mark.mysql
def test_changed_definition_rejects_old_preview_without_creating_ticket(test_database,tmp_path):
    from dataclasses import replace
    from sqlalchemy import select,func
    from retailq.models import Ticket
    from retailq.tools.catalog import ToolCatalog
    from retailq.tools.models import ToolAuditLog
    with run_server(TicketUpstream('zero').app) as url,TestClient(create_app(chat_settings(url,workflow_checkpoint_path=str(tmp_path/'changed.sqlite')))) as client:
        frames=dict(parse_sse(client.post('/api/chat/stream',json={'user_id':'ticket-owner',
            'message':'订单1001物流延迟，帮我建个工单'}).text))
        card=frames['ticket_preview'];cid=card['conversation_id'];turn=card['turn_id']
        system=client.app.state.tool_system;catalog=ToolCatalog()
        for entry in system.catalog.snapshot().definitions:
            catalog.register(replace(entry,description=entry.description+'变更') if entry.key.name=='create_ticket' else entry)
        system.catalog=catalog
        response=client.post(f'/api/conversations/{cid}/turns/{turn}/resume',json={
            'user_id':'ticket-owner','interrupt_id':card['interrupt_id'],'request_key':'f'*32,'confirm':True})
        assert 'done' in dict(parse_sse(response.text))
        with test_database.sessions() as s:
            assert s.scalar(select(func.count()).select_from(Ticket).where(Ticket.conversation_id==cid))==0
            audit=s.scalar(select(ToolAuditLog).where(ToolAuditLog.tool_call_id==card['tool_call_id']))
            assert audit.status=='权限拒绝'


@pytest.mark.mysql
def test_answer_stage_crash_can_replay_exact_committed_confirmation(test_database,tmp_path,monkeypatch):
    from sqlalchemy import select
    from retailq.models import Ticket
    from retailq.workflow.agent import AgentSteps
    from retailq.tools.models import ToolAuditLog

    async def fail_answer(self,state):
        raise RuntimeError('controlled answer stage interruption')

    with run_server(TicketUpstream('zero').app) as url, TestClient(create_app(chat_settings(
            url, workflow_checkpoint_path=str(tmp_path/'answer-crash.sqlite')))) as client:
        frames=dict(parse_sse(client.post('/api/chat/stream',json={'user_id':'answer-owner',
            'message':'订单1001物流延迟，帮我建个工单'}).text))
        card=frames['ticket_preview'];cid=card['conversation_id'];turn=card['turn_id']
        path=f'/api/conversations/{cid}/turns/{turn}/resume'
        body={'user_id':'answer-owner','interrupt_id':card['interrupt_id'],'request_key':'d'*32,'confirm':True}
        with monkeypatch.context() as patch:
            patch.setattr(AgentSteps,'answer',fail_answer)
            assert 'error' in dict(parse_sse(client.post(path,json=body).text))
        assert client.post(path,json={**body,'request_key':'e'*32}).status_code==409
        retry=client.post(path,json=body)
        assert retry.status_code==200 and 'done' in dict(parse_sse(retry.text))
        with test_database.sessions() as session:
            ticket,=session.scalars(select(Ticket).where(Ticket.conversation_id==cid)).all()
            assert ticket.ticket_no in retry.text
            audit,=session.scalars(select(ToolAuditLog).where(ToolAuditLog.tool_call_id==card['tool_call_id'])).all()
            assert audit.status=='成功'
