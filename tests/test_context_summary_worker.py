import asyncio
from dataclasses import replace

import pytest
from langchain_core.messages import AIMessage,HumanMessage

from retailq.config import Settings
from retailq.coordination import Coordinator
from retailq.conversation_context.contracts import SummaryBatch,SummaryResult
from retailq.conversation_context.tokens import TokenEstimator
from retailq.conversation_context.repository import ContextRepository
from tests.test_context_repository import completed_history

pytestmark=pytest.mark.anyio


def worker_parts(database):
    settings=Settings(_env_file=None,mysql_port=3307,mysql_database='retailq_test')
    repository=ContextRepository(database)
    cid,ids=completed_history(database)
    repository.advance_layer1(cid,'context-owner',expected_from=None,new_from=ids[6])
    batch=SummaryBatch('synthetic-batch',cid,'context-owner',None,ids[0],ids[5],ids[6],
        (HumanMessage('合成用户询问订单1001物流'),AIMessage('尚未解决')),(),100,layer2_tokens=1700,layer2_budget=1695)
    return settings,repository,batch


async def test_schedule_returns_and_dedupes_while_summary_model_is_blocked(test_database):
    from retailq.conversation_context.worker import SummaryWorker
    settings,repository,batch=worker_parts(test_database)
    entered=asyncio.Event();release=asyncio.Event()
    class Gateway:
        async def summarize_context(self,messages,*,max_tokens):
            entered.set();await release.wait();return SummaryResult('订单1001物流尚未解决。',100,20)
    worker=SummaryWorker(repository,Gateway(),Coordinator.for_settings(settings,bind_knowledge=False),settings,TokenEstimator(settings))
    try:
        assert worker.schedule(batch)
        await asyncio.wait_for(entered.wait(),1)
        assert repository.load_snapshot(batch.conversation_id,'context-owner').summary_upto_msg_id is None
        assert not worker.schedule(batch)
    finally:
        release.set();await worker.aclose()
    snapshot=repository.load_snapshot(batch.conversation_id,'context-owner')
    assert snapshot.summary_upto_msg_id==batch.upto_msg_id and len(snapshot.summaries)==1


async def test_summary_failure_leaves_anchors_for_new_worker_retry(test_database):
    from retailq.conversation_context.worker import SummaryWorker
    settings,repository,batch=worker_parts(test_database)
    class Gateway:
        fail=True
        async def summarize_context(self,messages,*,max_tokens):
            if self.fail:raise ValueError('synthetic failure')
            return SummaryResult('',100,0)
    gateway=Gateway();coordinator=Coordinator.for_settings(settings,bind_knowledge=False)
    first=SummaryWorker(repository,gateway,coordinator,settings,TokenEstimator(settings))
    assert first.schedule(batch);await first.aclose()
    assert repository.load_snapshot(batch.conversation_id,'context-owner').summary_upto_msg_id is None
    gateway.fail=False
    second=SummaryWorker(repository,gateway,coordinator,settings,TokenEstimator(settings))
    assert second.schedule(batch);await second.aclose()
    assert len(repository.load_snapshot(batch.conversation_id,'context-owner').summaries)==1


def test_blocked_summary_does_not_delay_actual_chat_done(test_database,tmp_path,monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from fastapi.testclient import TestClient
    from retailq.app import create_app
    from retailq.schemas import ChatRequest
    from tests.support.database import chat_settings
    from tests.support.servers import run_server
    from tests.support.workflow_upstream import WorkflowUpstream
    from tests.test_chat_api import parse_sse
    entered,release=Event(),Event()
    peer=WorkflowUpstream('zero');peer.intent='闲聊'
    with run_server(peer.app) as url,TestClient(create_app(chat_settings(url,context_window_tokens=18000,
            workflow_checkpoint_path=str(tmp_path/'async.sqlite')))) as client:
        runtime=client.app.state.chat_service.runtime
        async def blocked(*args,**kwargs):
            entered.set();await asyncio.to_thread(release.wait);return SummaryResult('用户持续询问订单1001物流，尚未解决。',100,30)
        monkeypatch.setattr(runtime.gateway,'summarize_context',blocked)
        repository=runtime.repository
        cid=None
        for n in range(18):
            turn=repository.start_turn(ChatRequest(user_id='async-owner',conversation_id=cid,
                message=f'订单1001物流第{n}轮，请持续核查。'+'固定合成诉求说明'*12))
            cid=turn.conversation_id
            repository.finalize(turn,{'user_id':'async-owner','answer':'演示订单1001待核查，还没有解决。'*12,'status':'completed','actions':[]})
        try:
            with ThreadPoolExecutor(max_workers=1) as pool:
                future=pool.submit(client.post,'/api/chat/stream',json={'user_id':'async-owner','conversation_id':cid,'message':'你好'})
                assert entered.wait(2)
                response=future.result(timeout=3)
                assert 'done' in dict(parse_sse(response.text))
                assert not release.is_set()
                assert ContextRepository(test_database).load_snapshot(cid,'async-owner').summary_upto_msg_id is None
        finally:release.set()
    assert len(ContextRepository(test_database).load_snapshot(cid,'async-owner').summaries)==1


async def test_two_workers_share_same_host_summary_lease(test_database):
    from retailq.conversation_context.worker import SummaryWorker
    settings,repository,batch=worker_parts(test_database)
    entered=asyncio.Event();release=asyncio.Event();calls=[]
    class Gateway:
        async def summarize_context(self,messages,*,max_tokens):
            calls.append('entered');entered.set();await release.wait();return SummaryResult('订单1001待核查。',100,20)
    one=SummaryWorker(repository,Gateway(),Coordinator.for_settings(settings,bind_knowledge=False),settings,TokenEstimator(settings))
    two=SummaryWorker(repository,Gateway(),Coordinator.for_settings(settings,bind_knowledge=False),settings,TokenEstimator(settings))
    assert one.schedule(batch);await asyncio.wait_for(entered.wait(),1)
    assert two.schedule(batch);await two.aclose()
    release.set();await one.aclose()
    assert calls==['entered']
    assert len(repository.load_snapshot(batch.conversation_id,'context-owner').summaries)==1


async def test_under_budget_and_stale_batches_never_call_model(test_database):
    from retailq.conversation_context.worker import SummaryWorker
    settings,repository,batch=worker_parts(test_database)
    class Gateway:
        async def summarize_context(self,*args,**kwargs):pytest.fail('no model call expected')
    worker=SummaryWorker(repository,Gateway(),Coordinator.for_settings(settings,bind_knowledge=False),settings,TokenEstimator(settings))
    assert not worker.schedule(replace(batch,layer2_tokens=1695))
    repository.append_summary(batch,SummaryResult('先前已完成',100,10))
    assert worker.schedule(batch);await worker.aclose()
    assert len(repository.load_snapshot(batch.conversation_id,'context-owner').summaries)==1


async def test_shutdown_cancels_blocked_model_without_covering_batch(test_database):
    from retailq.conversation_context.worker import SummaryWorker
    settings,repository,batch=worker_parts(test_database)
    entered=asyncio.Event()
    class Gateway:
        async def summarize_context(self,*args,**kwargs):
            entered.set();await asyncio.Event().wait()
    worker=SummaryWorker(repository,Gateway(),Coordinator.for_settings(settings,bind_knowledge=False),settings,TokenEstimator(settings))
    assert worker.schedule(batch);await asyncio.wait_for(entered.wait(),1)
    await asyncio.wait_for(worker.aclose(timeout_seconds=.01),1)
    assert repository.load_snapshot(batch.conversation_id,'context-owner').summary_upto_msg_id is None


@pytest.mark.parametrize('mode',['invalid','timeout','oversize'])
async def test_unusable_summary_never_advances_coverage(test_database,mode):
    from retailq.conversation_context.worker import SummaryWorker
    settings,repository,batch=worker_parts(test_database)
    settings=settings.model_copy(update={'context_summary_timeout_seconds':.01})
    if mode=='oversize':batch=replace(batch,messages=(HumanMessage('合成'*20000),))
    class Gateway:
        async def summarize_context(self,*args,**kwargs):
            if mode=='oversize':pytest.fail('oversize must be rejected before external call')
            if mode=='timeout':await asyncio.Event().wait()
            return SummaryResult('字'*201,100,100)
    worker=SummaryWorker(repository,Gateway(),Coordinator.for_settings(settings,bind_knowledge=False),settings,TokenEstimator(settings))
    assert worker.schedule(batch);await worker.aclose()
    assert repository.load_snapshot(batch.conversation_id,'context-owner').summary_upto_msg_id is None


def test_process_lease_and_restart_retry(test_database):
    import json
    import os
    import subprocess
    import sys
    settings,repository,batch=worker_parts(test_database)
    coordinator=Coordinator.for_settings(settings,bind_knowledge=False)
    env={**os.environ,'OPENBLAS_NUM_THREADS':'1','OMP_NUM_THREADS':'1','PYTHONIOENCODING':'utf-8'}
    command=[sys.executable,'-m','tests.support.context_summary_process',str(batch.conversation_id),
             str(batch.from_msg_id),str(batch.upto_msg_id),str(batch.captured_layer1_from_msg_id)]
    def invoke():
        result=subprocess.run(command,env=env,capture_output=True,text=True,encoding='utf-8',timeout=25,check=True)
        return json.loads(result.stdout.strip().splitlines()[-1])
    with coordinator.try_acquire('summary',str(batch.conversation_id)):
        assert invoke()=={'calls':0,'segments':0}
    assert invoke()=={'calls':1,'segments':1}
    assert invoke()=={'calls':0,'segments':1}
