"""Owned asynchronous jobs: immutable batch, separate lease, atomic append."""
import asyncio
from copy import deepcopy
import json
import logging
import time

from retailq.conversation_context.contracts import InvocationContext
from retailq.conversation_context.logging import invocation_scope
from retailq.conversation_context.summarization import build_summary_messages
from retailq.workflow.sql import write_sql

logger=logging.getLogger('retailq.context')


class SummaryWorker:
    def __init__(self,repository,gateway,coordinator,settings,estimator):
        self.repository,self.gateway,self.coordinator=repository,gateway,coordinator
        self.settings,self.estimator=settings,estimator
        self.tasks=set();self.inflight=set();self.closing=False

    def _log(self,event,batch,started=None,**extra):
        data={'event':'summary '+event,'conversation_id':batch.conversation_id,'user_id':batch.user_id,'batch_id':batch.batch_id,
              'from_msg_id':batch.from_msg_id,'upto_msg_id':batch.upto_msg_id,
              'captured_layer1_from_msg_id':batch.captured_layer1_from_msg_id,
              'expected_summary_upto_msg_id':batch.expected_summary_upto_msg_id,
              'layer2_tokens':batch.layer2_tokens,'layer2_budget':batch.layer2_budget,
              'elapsed_ms':round((time.monotonic()-started)*1000,2) if started is not None else 0,**extra}
        logger.info(json.dumps(data,ensure_ascii=False))

    def schedule(self,batch):
        if self.closing or batch.conversation_id in self.inflight:
            self._log('skip',batch,reason='closing' if self.closing else 'local_inflight');return False
        if batch.layer2_tokens<=batch.layer2_budget:
            self._log('skip',batch,reason='under_budget');return False
        batch=deepcopy(batch)
        self._log('trigger',batch,message=f'summary trigger 层2 约 {batch.layer2_tokens} token > 预算 {batch.layer2_budget}')
        self.inflight.add(batch.conversation_id)
        task=asyncio.create_task(self._run(batch))
        self.tasks.add(task);task.add_done_callback(self.tasks.discard)
        return True

    async def _run(self,batch):
        started=time.monotonic();lease=None;committing=False
        try:
            lease=self.coordinator.try_acquire('summary',str(batch.conversation_id))
            if lease is None:
                self._log('skip',batch,started,reason='peer_inflight');return
            snapshot=await asyncio.to_thread(self.repository.load_snapshot,batch.conversation_id,batch.user_id)
            if snapshot.summary_upto_msg_id!=batch.expected_summary_upto_msg_id:
                self._log('skip',batch,started,reason='stale_coverage');return
            messages=build_summary_messages(batch)
            cap=min(self.settings.max_output_tokens,864)
            cost=self.estimator.messages(messages)
            if cost+cap+self.settings.token_safety_margin>self.settings.context_window_tokens:
                self._log('fail',batch,started,reason='budget_insufficient',input_tokens_estimate=cost,
                    message='摘要整批原文与背景超出窗口，未拆批、未删除背景、未推进边界。');return
            self._log('start',batch,started,input_tokens_estimate=cost)
            metadata={'budget':{'window_tokens':self.settings.context_window_tokens,'breakdown':{'safety':self.settings.token_safety_margin,'output':cap}},
                'summaries':[s.content for s in batch.prior_summaries],
                'estimator':{'context_chinese_token_ratio':self.estimator.chinese_ratio,'context_ascii_chars_per_token':self.estimator.ascii_ratio},
                'from_msg_id':batch.from_msg_id,'upto_msg_id':batch.upto_msg_id}
            context=InvocationContext(tuple(messages),(),cost,'summary',batch.batch_id,metadata)
            with invocation_scope(context,conversation_id=batch.conversation_id,turn_id=batch.batch_id,event='summary_ctx',user_id=batch.user_id):
                async with asyncio.timeout(self.settings.context_summary_timeout_seconds):
                    result=await self.gateway.summarize_context(messages,max_tokens=cap)
            committing=True
            segment=await write_sql(self.repository.append_summary,batch,result)
            if segment is None:self._log('skip',batch,started,reason='stale_commit')
            else:self._log('done',batch,started,segment_no=segment.segment_no,summary=segment.content,
                input_tokens_estimate=segment.input_tokens_estimate,output_tokens_estimate=segment.output_tokens_estimate,
                message=f'summary done 第{segment.segment_no}段')
        except asyncio.CancelledError:
            self._log('skip' if committing else 'fail',batch,started,reason='cancelled_commit_unconfirmed' if committing else 'cancelled')
            raise
        except Exception as exc:
            self._log('fail',batch,started,reason=getattr(exc,'code',type(exc).__name__))
        finally:
            if lease is not None:lease.close()
            self.inflight.discard(batch.conversation_id)

    async def aclose(self,timeout_seconds=5):
        self.closing=True
        tasks=list(self.tasks)
        if not tasks:return
        _,pending=await asyncio.wait(tasks,timeout=timeout_seconds)
        for task in pending:task.cancel()
        if pending:
            # Transport cancellation is immediate; SQL writes have bounded DB timeouts.
            await asyncio.wait(pending,timeout=1)
