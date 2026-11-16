"""Register a new builtin in a running process and invoke it through AgentSteps."""
import argparse
import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

from langchain_core.messages import AIMessage,HumanMessage
from langchain_core.tools import tool
from retailq.config import Settings
from retailq.gateway import OpenAIModelGateway
from retailq.tools.contracts import ToolDefinition,ToolKey,ToolPolicy
from retailq.tools.mcp import ToolSystem
from retailq.tools.runtime import ToolContext,build_registry
from retailq.workflow.agent import AgentSteps,run_bare_agent
from retailq.workflow.contracts import AgentDecision


def register_hours(catalog):
    def bind(repository,context):
        @tool('query_store_hours',args_schema={'type':'object','properties':{},'additionalProperties':False})
        async def hours() -> dict:
            """查询门店营业时间；返回本章演示时间，非真实门店信息。"""
            return {'source':'demo','hours':'09:00—18:00'}
        return hours
    catalog.register(ToolDefinition(ToolKey('builtin','query_store_hours'),
        '查询门店营业时间，演示数据。',{'type':'object','properties':{},'additionalProperties':False},bind,ToolPolicy('read')))


class ControlledGateway:
    async def decide_agent(self,messages,tools,**kwargs):
        receipts=[m for m in messages if m.type=='tool']
        calls=[] if receipts else [{'id':'hours','name':'query_store_hours','args':{}}]
        return AgentDecision(AIMessage(content='' if calls else '{"actions":[]}',tool_calls=calls),())

    async def stream_answer(self,messages,**kwargs):
        receipt=next(m for m in messages if m.type=='tool')
        data=json.loads(receipt.content)['data']
        yield SimpleNamespace(text='演示营业时间：'+data['hours'],finish_reason='stop',usage=None)


async def run(args):
    settings=Settings();system=ToolSystem(settings)
    before=system.catalog.snapshot()
    register_hours(system.catalog)
    assert 'query_store_hours' not in [d.key.name for d in before.definitions]
    # No MCP dependency needed for this builtin-only registration demonstration.
    context=ToolContext(0,'registration-demo')
    registry=build_registry(None,context,settings,snapshot=system.catalog.snapshot())
    gateway=ControlledGateway() if args.mode=='controlled' else OpenAIModelGateway(settings)
    try:
        state=await run_bare_agent({'route':'business','raw_question':args.question,'messages':[HumanMessage(args.question)]},
            AgentSteps(gateway,registry,settings,lambda e:None))
        return {'registered':'query_store_hours','status':state['status'],'steps':state['agent']['step'],'answer':state['answer']}
    finally:
        await registry.drain();await system.aclose()
        if isinstance(gateway,OpenAIModelGateway):await gateway.aclose()


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mode',choices=('controlled','live'),default='controlled')
    parser.add_argument('--question',default='门店几点开门？')
    print(json.dumps(asyncio.run(run(parser.parse_args(argv))),ensure_ascii=False,indent=2))


if __name__=='__main__':main()
