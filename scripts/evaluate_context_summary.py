"""Frozen synthetic summary evaluation; semantic decisions remain explicit."""
import argparse
import asyncio
from dataclasses import asdict
from hashlib import sha256
import json
from pathlib import Path
import subprocess

from langchain_core.messages import AIMessage,HumanMessage,ToolMessage,messages_to_dict

from retailq.config import Settings
from retailq.conversation_context.contracts import SummaryBatch,SummarySegment
from retailq.conversation_context.summarization import build_summary_messages
from retailq.gateway import OpenAIModelGateway


ROOT=Path(__file__).resolve().parents[1]
CASES=ROOT/'evals/ch07_summary_cases.jsonl'


def summarize_report(report):
    rows=report.get('rows',[])
    failed=[r['id'] for r in rows if not r.get('protocol_valid') or not all(r.get('identifier_checks',{}).values())
            or (r.get('expect_empty') and r.get('result',{}).get('content')) or (r.get('author_review') or {}).get('pass') is False]
    pending=[r['id'] for r in rows if (r.get('author_review') or {}).get('pass') is not True and r['id'] not in failed]
    status='fail' if failed or not rows else 'pending' if pending or report.get('run_complete') is False else 'pass'
    return {'status':status,'total':len(rows),'failed':failed,'pending':pending,
            'protocol_valid':sum(bool(r.get('protocol_valid')) for r in rows)}


def receipt_digest(row):
    value={k:v for k,v in row.items() if k not in ('author_review','receipt_sha256')}
    return sha256(json.dumps(value,ensure_ascii=False,sort_keys=True).encode('utf-8')).hexdigest()


def write_report(path,report):
    path.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')


async def run(output):
    target=Path(output);target.mkdir(parents=True,exist_ok=False)
    raw=CASES.read_bytes();cases=[json.loads(line) for line in raw.decode('utf-8').splitlines() if line.strip()]
    settings=Settings()
    if not settings.is_ready:raise ValueError('Configure existing chat upstream before evaluation')
    source_paths=('retailq/prompts/conversation_summary.txt','retailq/conversation_context/summarization.py','retailq/gateway.py')
    report={'run_complete':False,'cases_sha256':sha256(raw).hexdigest(),'expected_total':len(cases),'model':settings.openai_model,
        'source_git_sha':subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip(),
        'source_files':{p:sha256((ROOT/p).read_bytes()).hexdigest() for p in source_paths},'rows':[]}
    gateway=OpenAIModelGateway(settings)
    try:
        for case in cases:
            originals=[]
            for item in case['messages']:
                if item['role']=='user':originals.append(HumanMessage(content=item['content']))
                elif item['role']=='tool':originals.append(ToolMessage(content=item['content'],tool_call_id=item.get('tool_call_id','synthetic'),name=item.get('name','synthetic')))
                else:originals.append(AIMessage(content=item['content']))
            background=tuple(SummarySegment(i+1,i*2+1,i*2+2,text,0,0) for i,text in enumerate(case.get('background',[])))
            batch=SummaryBatch(case['id'],0,'synthetic-eval',None,1,2,3,tuple(originals),background,0)
            messages=build_summary_messages(batch)
            row={'id':case['id'],'expected_facts':case['expected_facts'],'forbidden_facts':case['forbidden_facts'],
                 'expect_empty':case.get('expect_empty',False),'messages':messages_to_dict(messages),'observations':[],
                 'protocol_valid':False,'identifier_checks':{},'author_review':None}
            async def observe(value):row['observations'].append(value)
            try:
                result=await gateway.summarize_context(messages,max_tokens=min(settings.max_output_tokens,864),observer=observe,call_id=case['id'])
                row['result']=asdict(result);row['protocol_valid']=True
                row['identifier_checks']={value:value in result.content for value in case['identifier_strings']}
            except Exception as exc:
                row['error']={'type':type(exc).__name__,'code':getattr(exc,'code',None)}
            row['receipt_sha256']=receipt_digest(row)
            report['rows'].append(row);report['summary']=summarize_report(report)
            write_report(target/'report.json',report)
        report['run_complete']=True;report['summary']=summarize_report(report);write_report(target/'report.json',report)
        return report
    finally:await gateway.aclose()


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    commands=parser.add_subparsers(dest='command',required=True)
    start=commands.add_parser('run');start.add_argument('--output',required=True)
    review=commands.add_parser('review');review.add_argument('--report',required=True)
    args=parser.parse_args(argv)
    if args.command=='run':report=asyncio.run(run(args.output))
    else:
        report=json.loads(Path(args.report).read_text(encoding='utf-8'))
        if (report.get('cases_sha256')!=sha256(CASES.read_bytes()).hexdigest() or
                len(report.get('rows',[]))!=report.get('expected_total') or
                any(r.get('receipt_sha256')!=receipt_digest(r) for r in report.get('rows',[]))):
            print(json.dumps({'status':'fail','reason':'source_or_receipt_mismatch'}));return 1
    result=summarize_report(report);print(json.dumps(result,ensure_ascii=False))
    return {'pass':0,'fail':1,'pending':2}[result['status']]


if __name__=='__main__':raise SystemExit(main())
