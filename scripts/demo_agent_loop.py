"""Run the explicit loop before introducing graph orchestration."""
import argparse
import asyncio
import json
from pathlib import Path

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from retailq.config import Settings
from retailq.gateway import ModelChunk, OpenAIModelGateway
from retailq.tools.runtime import ToolContext, build_registry
from retailq.workflow.agent import AgentSteps, run_bare_agent
from retailq.workflow.contracts import AgentDecision


class DemoGateway:
    """A labeled simulated model; executes the real existing read-only tools."""
    async def decide_agent(self,messages,tools,*,max_tokens,allow_tools=True):
        receipts = [m for m in messages if m.type=='tool']
        if not receipts: name = 'query_order'
        elif receipts[-1].name=='query_order':
            if json.loads(receipts[-1].content)['ok']: name = 'query_logistics'
            else: name = None
        else: name = None
        if not allow_tools:name=None
        calls = [{'id':f'demo_{len(receipts)}','name':name,'args':{'order_id':'1001'}}] if name else []
        print(json.dumps({'model':'controlled_simulation','tool_request':name},ensure_ascii=False))
        return AgentDecision(AIMessage(content='' if calls else '{"actions":[]}',tool_calls=calls),())

    async def stream_answer(self,messages,*,max_tokens,tools=()):
        for text in ['已按中间结果先查订单，再查物流。','这些均为随机演示数据，非真实订单接口。']:
            yield ModelChunk(text)
        yield ModelChunk(finish_reason='stop')


async def run(args):
    settings = Settings()
    gateway = DemoGateway() if args.mode=='controlled' else OpenAIModelGateway(settings)
    def emit(event): print(json.dumps({'event':event.event,**event.data},ensure_ascii=False))
    prompt=(Path(__file__).resolve().parents[1]/'retailq/prompts/workflow_agent.txt').read_text(encoding='utf-8')
    messages = [SystemMessage(content=prompt),
                HumanMessage(content=args.question)]
    try:
        from retailq.tools.mcp import ToolSystem
        system=ToolSystem(settings)
        context=ToolContext(0,'bare-demo')
        registry=build_registry(None,context,settings,snapshot=await system.discover(context))
        result = await run_bare_agent({'raw_question':args.question,'messages':messages},
            AgentSteps(gateway,registry,settings,emit))
        print(json.dumps({'status':result['status'],'steps':result['agent']['step'],
                          'model_calls':result['agent']['model_calls']},ensure_ascii=False))
        return 0 if result['finish_reason']=='stop' else 1
    finally:
        if isinstance(gateway,OpenAIModelGateway): await gateway.aclose()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mode',choices=('controlled','real'),default='controlled')
    parser.add_argument('--question',default='先查订单1001状态，再查物流位置，两个都需要。')
    args = parser.parse_args(argv)
    return asyncio.run(run(args))


if __name__=='__main__': raise SystemExit(main())
