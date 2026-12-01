import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select,func
from retailq.app import create_app
from retailq.models import Ticket
from retailq.tools.models import ToolAuditLog
from tests.support.database import chat_settings
from tests.support.servers import run_server
from tests.support.ticket_upstream import TicketUpstream
from tests.test_chat_api import parse_sse


@pytest.mark.mysql
@pytest.mark.parametrize('confirm,omit',[(True,False),(False,False),(True,True)])
def test_missing_description_then_preview_confirm_or_cancel(test_database,tmp_path,confirm,omit):
    peer=TicketUpstream('zero')
    peer.omit_ticket_number=omit
    with run_server(peer.app) as url,TestClient(create_app(chat_settings(url,workflow_checkpoint_path=str(tmp_path/'ticket.sqlite')))) as client:
        first=dict(parse_sse(client.post('/api/chat/stream',json={'user_id':'ticket-owner','message':'帮我建个工单'}).text))
        assert 'done' in first and 'ticket_preview' not in first
        cid=first['meta']['conversation_id']
        events=parse_sse(client.post('/api/chat/stream',json={'user_id':'ticket-owner','conversation_id':cid,
            'message':'订单1001的杯子收到时已经破损，请售后处理'}).text)
        frames=dict(events)
        assert 'ticket_preview' in frames and 'paused' in frames and 'error' not in frames
        card=frames['ticket_preview'];turn=frames['meta']['turn_id']
        assert card['description']=='订单1001的杯子收到时已经破损，请售后处理'
        with test_database.sessions() as s:
            assert s.scalar(select(func.count()).select_from(Ticket).where(Ticket.conversation_id==cid))==0
            assert s.scalar(select(func.count()).select_from(ToolAuditLog).where(ToolAuditLog.tool_call_id==card['tool_call_id']))==0
        endpoint=f'/api/conversations/{cid}/turns/{turn}/resume'
        body={'user_id':'ticket-owner','interrupt_id':card['interrupt_id'],'request_key':'a'*32,
              **({'confirm':True} if confirm else {'cancel':True})}
        response=client.post(endpoint,json=body);resumed=dict(parse_sse(response.text))
        assert response.status_code==200 and 'done' in resumed and 'error' not in resumed
        replay=dict(parse_sse(client.post(endpoint,json=body).text))
        assert replay['meta']['replayed']
        with test_database.sessions() as s:
            rows=s.scalars(select(Ticket).where(Ticket.conversation_id==cid)).all()
            audits=s.scalars(select(ToolAuditLog).where(ToolAuditLog.tool_call_id==card['tool_call_id'])).all()
            assert len(rows)==int(confirm) and len(audits)==1
            assert audits[0].status==('成功' if confirm else '权限拒绝')
            if confirm:assert rows[0].ticket_no in response.text


@pytest.mark.mysql
@pytest.mark.anyio
async def test_two_real_interrupts_in_one_turn_keep_separate_claims_and_budget(test_database,tmp_path):
    import time
    from langgraph.graph import StateGraph,START,END
    from langgraph.types import interrupt,Command
    from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
    from retailq.config import Settings
    from retailq.repositories import ChatRepository
    from retailq.schemas import ChatRequest
    from retailq.tools.runtime import ToolContext,build_registry
    from retailq.workflow.contracts import WorkflowState
    from retailq.workflow.repository import WorkflowRepository
    from retailq.workflow.pending import pending_from_snapshot
    from retailq.workflow.ticket_steps import TicketSteps
    from retailq.workflow.models import WorkflowTurn
    workflow=WorkflowRepository(test_database)
    turn=workflow.start_turn(ChatRequest(user_id='two-pauses',message='订单1001延迟，帮我建个工单'))
    settings=Settings(_env_file=None)
    registry=build_registry(ChatRepository(test_database),ToolContext(turn.conversation_id,'two-pauses',
        turn_id=turn.turn_id,user_message_id=turn.user_message_id),settings)
    call={'id':'two-pause-ticket','name':'create_ticket','args':{'description':'订单1001延迟','ticket_type':'咨询'}}
    tickets=TicketSteps(registry,workflow,turn,deadline=time.monotonic()+90)
    async def order(state):
        choice=interrupt({'kind':'order_selector','conversation_id':turn.conversation_id,'turn_id':turn.turn_id,
            'options':[],'message':'选单','can_cancel':True,'pause_budget':{'remaining_active_seconds':90}})
        return {'order_id':choice['order_id']}
    async def ticket(state):
        grant=await tickets.before_execute(state,call)
        outcome=await registry.execute(call,grant=grant)
        return {'answer':outcome.payload['data']['ticket_no']}
    async with AsyncSqliteSaver.from_conn_string(str(tmp_path/'two.sqlite')) as saver:
        builder=StateGraph(WorkflowState);builder.add_node('order',order);builder.add_node('ticket',ticket)
        builder.add_edge(START,'order');builder.add_edge('order','ticket');builder.add_edge('ticket',END)
        graph=builder.compile(checkpointer=saver);config={'configurable':{'thread_id':'two'}}
        await graph.ainvoke({'conversation_id':turn.conversation_id,'turn_id':turn.turn_id,'user_id':'two-pauses',
            'ticket_request':{'description':'订单1001延迟'}},config)
        first=pending_from_snapshot(await graph.aget_state(config),120)
        workflow.save_pending(turn,'two-pauses',first,90)
        first_selection={'interrupt_id':first['interrupt_id'],'order_id':'1001'}
        workflow.claim_resume(turn,'two-pauses',first['interrupt_id'],'d'*32,first_selection)
        await graph.ainvoke(Command(resume=first_selection),config)
        second=pending_from_snapshot(await graph.aget_state(config),120)
        assert second['kind']=='ticket_preview' and second['interrupt_id']!=first['interrupt_id']
        assert second['pause_budget']['remaining_active_seconds']<=90
        workflow.save_pending(turn,'two-pauses',second,second['pause_budget']['remaining_active_seconds'])
        second_selection={'interrupt_id':second['interrupt_id'],'confirm':True}
        workflow.claim_resume(turn,'two-pauses',second['interrupt_id'],'e'*32,second_selection)
        result=await graph.ainvoke(Command(resume=second_selection),config)
        assert result['answer'].startswith('T')
    with test_database.sessions() as s:
        assert len(s.get(WorkflowTurn,turn.turn_id).payload['resume_claims'])==2


@pytest.mark.mysql
def test_production_graph_can_select_order_then_confirm_ticket(test_database,tmp_path):
    peer=TicketUpstream('zero')
    with run_server(peer.app) as url,TestClient(create_app(chat_settings(
            url,workflow_checkpoint_path=str(tmp_path/'production-two.sqlite')))) as client:
        response=client.post('/api/chat/stream',json={'user_id':'two-pauses','message':
            '先选订单，杯子收到时破损，帮我建个售后工单'})
        order=dict(parse_sse(response.text))['order_selector']
        cid,turn=order['conversation_id'],order['turn_id']
        path=f'/api/conversations/{cid}/turns/{turn}/resume'
        response=client.post(path,json={'user_id':'two-pauses','interrupt_id':order['interrupt_id'],
            'request_key':'a'*32,'order_id':order['options'][0]['order_id']})
        preview=dict(parse_sse(response.text))['ticket_preview']
        assert preview['interrupt_id']!=order['interrupt_id'] and preview['ticket_type']=='售后'
        response=client.post(path,json={'user_id':'two-pauses','interrupt_id':preview['interrupt_id'],
            'request_key':'b'*32,'confirm':True})
        assert 'done' in dict(parse_sse(response.text))
        with test_database.sessions() as s:
            ticket,=s.scalars(select(Ticket).where(Ticket.conversation_id==cid)).all()
            assert ticket.ticket_no in response.text
