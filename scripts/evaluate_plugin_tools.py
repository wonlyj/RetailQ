"""Frozen prompt-selection evaluation; reports selection separately from execution."""
import argparse
import asyncio
from hashlib import sha256
import json
from pathlib import Path
import time

from langchain_core.messages import HumanMessage,SystemMessage
from retailq.config import Settings
from retailq.gateway import OpenAIModelGateway


def score_case(case,observed):
    events=observed.get('events',[])
    checks=[]
    if 'expected_intent' in case:checks.append(observed.get('intent')==case['expected_intent'])
    if 'expected_tool' in case:
        executed=[d.get('name') for kind,d in events if kind=='tool_status' and d.get('status')=='completed']
        checks.append(case['expected_tool']==observed.get('selected_tool') or case['expected_tool'] in executed)
    if 'expected_ticket_preview' in case:
        checks.append(any(k=='ticket_preview' for k,d in events)==case['expected_ticket_preview'])
    if not observed.get('intent') and not any(k=='done' for k,d in events):checks.append(False)
    return {'id':case['id'],'passed':bool(checks) and all(checks) and not observed.get('error'),
            'observed':observed}


async def evaluate(cases,output):
    output.mkdir(parents=True,exist_ok=False)
    settings=Settings();gateway=OpenAIModelGateway(settings)
    prompt_path=Path('retailq/prompts/workflow_intent.txt')
    prompt=prompt_path.read_text(encoding='utf-8')
    # Fixed capability examples are supplied as data; they do not alter permissions.
    capabilities=[{'name':'query_logistics','description':'按订单号查物流轨迹'},
                  {'name':'query_warranty','description':'按商品编号查在保情况'},
                  {'name':'query_return_progress','description':'按订单号查退货处理进度'},
                  {'name':'query_store_hours','description':'查门店营业时间'},
                  {'name':'create_ticket','description':'明确请求建工单，须后续用户确认'}]
    results=[]
    try:
        for case in cases:
            messages=[SystemMessage(prompt),HumanMessage(case['question']),
                HumanMessage('[context_data]\n'+json.dumps({'current_question_index':1,'runtime':{'available_tools':capabilities}},ensure_ascii=False))]
            try:
                value,charge=await gateway.classify_intent(messages,max_tokens=256)
                observed={'intent':value.intent,'confidence':value.confidence}
            except Exception as exc:observed={'error':getattr(exc,'code',type(exc).__name__)}
            row=score_case(case,observed);results.append(row)
            (output/(case['id']+'.json')).write_text(json.dumps({'case':case,'result':row},ensure_ascii=False,indent=2),encoding='utf-8')
        report={'kind':'prompt_intent_only','executed_tools':False,'prompt_sha256':sha256(prompt.encode()).hexdigest(),
            'total':len(results),'passed':sum(r['passed'] for r in results),'results':results}
        (output/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        return 0 if report['passed']==report['total'] else 1
    finally:await gateway.aclose()


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cases',default='evals/ch08_tool_cases.jsonl');parser.add_argument('--output',required=True)
    args=parser.parse_args(argv)
    cases=[json.loads(line) for line in Path(args.cases).read_text(encoding='utf-8').splitlines() if line.strip()]
    return asyncio.run(evaluate(cases,Path(args.output)))


if __name__=='__main__':raise SystemExit(main())
