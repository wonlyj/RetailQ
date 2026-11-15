from datetime import datetime

from fastapi.testclient import TestClient
from sqlalchemy import select

from retailq.app import create_app
from retailq.config import Settings
from retailq.models import Conversation, Message
from retailq.conversation_context.models import ConversationSummary
from retailq.workflow.models import WorkflowTurn, WorkflowAction
from retailq.workflow.repository import digest


def local_settings():
    return Settings(mysql_port=3307,mysql_database='retailq_test',openai_api_key='',knowledge_enabled=False)


def facts(db):
    with db.sessions() as s:
        return repr(([(x.id,x.summary_upto_msg_id,x.layer1_from_msg_id,x.updated_at) for x in s.scalars(select(Conversation))],
          [(x.id,x.content) for x in s.scalars(select(Message))],
          [(x.id,x.content) for x in s.scalars(select(ConversationSummary))],
          [(x.action_id,x.status,x.result) for x in s.scalars(select(WorkflowAction))]))


def test_list_all_sorted_with_unicode_preview_and_empty_summary(test_database):
    ids=[];preview='第一问😀\n'+ '商品颜色和订单情况'*4
    with test_database.sessions.begin() as s:
        for n in range(25):
            c=Conversation(user_id='HistoryOwner',created_at=datetime(2026,1,1),updated_at=datetime(2026,1,2))
            s.add(c);s.flush();ids.append(c.id)
            m=Message(conversation_id=c.id,role='user',content=preview);s.add(m);s.flush()
            if n==0:s.add(ConversationSummary(conversation_id=c.id,segment_no=1,from_msg_id=m.id,upto_msg_id=m.id,content='',input_tokens_estimate=0,output_tokens_estimate=0))
        s.add(Conversation(user_id='historyowner'))
    before=facts(test_database)
    with TestClient(create_app(local_settings())) as client:
        assert client.app.state.gateway is None
        response=client.get('/api/conversations',params={'user_id':'HistoryOwner'})
        assert response.status_code==200,response.text
        rows=response.json()['conversations']
        assert [x['id'] for x in rows]==list(map(str,reversed(ids)))
        assert all(x['preview']==preview[:20] for x in rows)
        assert [x['id'] for x in rows if x['has_summary']]==[str(ids[0])]
    assert facts(test_database)==before


def test_full_240_raw_messages_owner_and_no_writes(test_database):
    with test_database.sessions.begin() as s:
        c=Conversation(user_id='HistoryOwner');s.add(c);s.flush();cid=c.id
        expected=[]
        for n in range(240):
            content=f'原文{n}😀\n第二行'
            m=Message(conversation_id=cid,role='user' if n%2==0 else 'assistant',content=content)
            s.add(m);s.flush();expected.append((str(m.id),m.role,content))
        s.add_all([Message(conversation_id=cid,role='assistant',content=None,tool_calls=[{'id':'old'}]),Message(conversation_id=cid,role='tool',content='large raw result')])
    before=facts(test_database)
    with TestClient(create_app(local_settings())) as client:
        path=f'/api/conversations/{cid}/messages'
        response=client.get(path,params={'user_id':'HistoryOwner'})
        assert response.status_code==200,response.text
        assert response.json()['conversation_id']==str(cid)
        assert [(x['id'],x['role'],x['content']) for x in response.json()['messages']]==expected
        for other in ('historyowner','stranger'):
            assert client.get(path,params={'user_id':other}).status_code==404
    assert facts(test_database)==before


def test_restored_metadata_corruption_preserves_raw_answer(test_database):
    with test_database.sessions.begin() as s:
        c=Conversation(user_id='HistoryOwner');s.add(c);s.flush();cid=c.id
        u=Message(conversation_id=cid,role='user',content='登记');s.add(u);s.flush()
        for n in range(2):
            a=Message(conversation_id=cid,role='assistant',content=f'完整答复{n}');s.add(a);s.flush()
            final={'evidence':None,'actions':['ticket']};tid=f'{n+1:032x}'
            t=WorkflowTurn(turn_id=tid,conversation_id=cid,user_message_id=u.id if n==0 else a.id,
                final_message_id=a.id,status='completed',payload={'final':final,'final_hash':digest(final) if n==0 else 'broken'})
            s.add(t);s.flush()
            s.add(WorkflowAction(action_id=f'{n+5:032x}',turn_id=tid,origin_assistant_message_id=a.id,kind='ticket',status='completed',tool_call_id=f'action-{n}',result={'ticket_no':f'T-DEMO{n}'}))
    before=facts(test_database)
    with TestClient(create_app(local_settings())) as client:
        rows=client.get(f'/api/conversations/{cid}/messages',params={'user_id':'HistoryOwner'}).json()['messages']
        assert rows[1]['turn_id']==f'{1:032x}' and rows[1]['actions'][0]['status']=='completed'
        assert rows[2]['content']=='完整答复1' and rows[2]['actions']==[] and rows[2]['citations']==[]
        assert rows[2]['status']=='metadata_invalid'
    assert facts(test_database)==before


def test_history_readable_when_budget_insufficient_with_valid_citations(test_database,tmp_path):
    from pydantic import SecretStr
    from dataclasses import asdict
    from retailq.schemas import ChatRequest
    from retailq.knowledge.answer import prepare_bundle
    from retailq.workflow.repository import WorkflowRepository
    from tests.test_rag_answer import retrieval
    repo=WorkflowRepository(test_database)
    turn=repo.start_turn(ChatRequest(user_id='HistoryOwner',message='运费'))
    bundle=prepare_bundle(retrieval(1),system_prompt='政策',input_budget=6000)
    final=repo.finalize(turn,{'user_id':'HistoryOwner','answer':'10元[1]','status':'completed','actions':[],
        'evidence':{'citations':[asdict(c) for c in bundle.citations]}})
    settings=local_settings().model_copy(update={'openai_api_key':SecretStr('synthetic-no-network'),'openai_base_url':'http://127.0.0.1:9',
        'context_window_tokens':8192,'workflow_checkpoint_path':str(tmp_path/'read-only.sqlite')})
    before=facts(test_database)
    with TestClient(create_app(settings)) as client:
        assert client.app.state.chat_service is None
        assert client.app.state.workflow_failure.code=='context_budget_insufficient'
        response=client.get(f'/api/conversations/{turn.conversation_id}/messages',params={'user_id':'HistoryOwner'})
        assert response.status_code==200
        row=response.json()['messages'][-1]
        assert row['id']==str(final.message_id) and row['citations'][0]['number']==1
        assert isinstance(row['citations'][0]['chunk_id'],str)
    assert facts(test_database)==before


def test_legacy_rag_citations_and_source_binding_survive_server_restore(test_database):
    from dataclasses import asdict
    import json
    from retailq.knowledge.answer import prepare_bundle
    from tests.test_rag_answer import retrieval
    bundle=prepare_bundle(retrieval(1),system_prompt='政策',input_budget=6000)
    with test_database.sessions.begin() as session:
        c=Conversation(user_id='HistoryOwner');session.add(c);session.flush();cid=c.id
        session.add(Message(conversation_id=cid,role='user',content='旧运费咨询'))
        answer=Message(conversation_id=cid,role='assistant',content='旧回答10元[1]');session.add(answer);session.flush();mid=answer.id
        payload={'rag_finalization':{'assistant_message_id':mid},'rag_evidence':{'citations':[asdict(x) for x in bundle.citations]}}
        session.add(Message(conversation_id=cid,role='tool',tool_call_id='legacy-rag',content=json.dumps(payload,ensure_ascii=False)))
    before=facts(test_database)
    with TestClient(create_app(local_settings())) as client:
        row=client.get(f'/api/conversations/{cid}/messages',params={'user_id':'HistoryOwner'}).json()['messages'][-1]
        assert row['content']=='旧回答10元[1]' and row['citations'][0]['number']==1
        assert row['tool_call_id']=='legacy-rag' and row['turn_id'] is None
        response=client.get(f'/api/conversations/{cid}/tool-calls/legacy-rag/sources',params={'user_id':'HistoryOwner'})
        assert response.status_code==200 and response.json()['citations']==row['citations']
    assert facts(test_database)==before

