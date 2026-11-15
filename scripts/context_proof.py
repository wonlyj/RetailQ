"""Independent structural proof for chapter seven captured receipts."""
import argparse
from hashlib import sha256
import json
from pathlib import Path


def content_hash(content):
    return sha256(json.dumps(content,ensure_ascii=False,sort_keys=True).encode('utf-8')).hexdigest()


def verify_report(report):
    errors=[]
    try:
        rows=report['rows'];profile=report['profile'];config=report['identity']['context_config']
        if not report['run_complete'] or len(rows)!=report['expected_total'] or len(rows)<24:errors.append('incomplete_run')
        if any(r['http_status']!=200 or r['terminal']!='done' or not r.get('answer') for r in rows):errors.append('turn_failed')
        wanted={'window':18000 if profile=='demo' else 131072,'output':2000,'input':2000,'steps':3,'tool_result':1200,'top_k':5}
        if config!=wanted:errors.append('effective_config')
        b=report['identity']['initial_budget']
        if profile=='demo' and (b['history_tokens'],b['layer1_tokens'],b['layer2_tokens'])!=(5650,3954,1695):errors.append('initial_demo_budget')
        messages=report['messages'];audits=report['audits'];events=report['events']
        if len(messages)<len(rows)*2 or any(m.get('sha256')!=content_hash(m['content']) for m in messages):errors.append('raw_originals')
        checkpoint=audits[-1]['checkpoint']
        hashes={m['id']:m['sha256'] for m in checkpoint['messages']}
        if not checkpoint['id'] or any(hashes.get('message:'+m['id'])!=m['sha256'] for m in messages):errors.append('checkpoint_raw_history')
        seen={}
        for audit in audits:
            for segment in audit['summaries']:
                number=segment['segment_no'];digest=content_hash(segment)
                if number in seen and seen[number]!=digest:errors.append('summary_rewritten')
                seen[number]=digest
                if not segment['from_msg_id']<=segment['upto_msg_id']<audit['layer1_from_msg_id']:errors.append('coverage_boundary')
        wire=[e for e in events if e.get('event') in ('model_ctx','history_ctx','summary_ctx')]
        if not wire:errors.append('missing_wire')
        for event in wire:
            budget=event['budget']
            if event['input_tokens_estimate']+budget['breakdown']['output']+budget['breakdown']['safety']>budget['window_tokens']:errors.append('wire_overflow')
        history={e.get('turn_id') for e in wire if e['event']=='history_ctx'}
        if any(r['turn_id'] not in history for r in rows):errors.append('missing_history_ctx')
        prefixes={content_hash({'system':e['messages'][0],'tools':e['tools']}) for e in wire if e['event']=='model_ctx'}
        if len(prefixes)>1:errors.append('variable_agent_prefix')
        demotes=[e for e in events if e.get('event')=='context demote']
        if profile=='default':
            if seen or demotes:errors.append('default_compressed')
        else:
            if len(seen)<2 or not demotes or len([e for e in events if e.get('event')=='summary done'])<2:errors.append('missing_cascade')
            if '1001' not in rows[-1]['answer']:errors.append('earliest_order_recall')
    except (KeyError,TypeError,ValueError,IndexError):errors.append('missing_or_invalid_receipt')
    return {'status':'fail' if errors else 'pass','errors':sorted(set(errors))}


def main(argv=None):
    parser=argparse.ArgumentParser();parser.add_argument('--report',required=True);args=parser.parse_args(argv)
    result=verify_report(json.loads(Path(args.report).read_text('utf-8')));print(json.dumps(result,ensure_ascii=False))
    return 0 if result['status']=='pass' else 1

if __name__=='__main__':raise SystemExit(main())
