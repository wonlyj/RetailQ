"""Isolated test worker; never resets data or calls an external model."""
import asyncio
import json
import sys

from retailq.config import Settings
from retailq.coordination import Coordinator
from retailq.db import Database
from retailq.conversation_context.contracts import SummaryBatch, SummaryResult
from retailq.conversation_context.repository import ContextRepository
from retailq.conversation_context.tokens import TokenEstimator
from retailq.conversation_context.worker import SummaryWorker


async def main():
    settings=Settings(mysql_host='127.0.0.1',mysql_port=3307,mysql_database='retailq_test')
    database=Database(settings);repository=ContextRepository(database)
    cid,start,end,l1=map(int,sys.argv[1:])
    batch=SummaryBatch('process-batch',cid,'context-owner',None,start,end,l1,(),(),0,
                       layer2_tokens=1700,layer2_budget=1695)
    calls=[]
    class Gateway:
        async def summarize_context(self,*args,**kwargs):
            calls.append(1);return SummaryResult('合成订单1001待核查。',100,20)
    worker=SummaryWorker(repository,Gateway(),Coordinator.for_settings(settings,bind_knowledge=False),settings,TokenEstimator(settings))
    try:
        worker.schedule(batch);await worker.aclose()
        print(json.dumps({'calls':len(calls),'segments':len(repository.load_snapshot(cid,'context-owner').summaries)}))
    finally:database.close()


if __name__=='__main__':asyncio.run(main())
