"""Capture fixed long conversations against an already configured local server."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import time
import subprocess
from urllib.request import Request,urlopen
from urllib.error import HTTPError
from uuid import uuid4

from scripts.context_proof import verify_report,content_hash

ROOT=Path(__file__).resolve().parents[1]
CASES=ROOT/'evals/ch07_conversation_cases.jsonl'


def summarize_report(report):
    proof=verify_report(report);rows=report.get('rows',[])
    failed=[r['id'] for r in rows if (r.get('author_review') or {}).get('pass') is False]
    pending=[r['id'] for r in rows if not (r.get('author_review') or {}).get('pass') is True]
    status='fail' if proof['status']=='fail' or failed else 'pending' if pending else 'pass'
    return {'status':status,'proof':proof,'failed':failed,'pending':pending,'total':len(rows)}


def json_request(base,path,body=None):
    request=Request(base+path,data=json.dumps(body,ensure_ascii=False).encode('utf-8') if body is not None else None,
        headers={'Content-Type':'application/json'})
    with urlopen(request,timeout=150) as response:return json.load(response)


def write(path,report):
    path.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')


def validate_profile(profile,identity):
    wanted={'window':18000 if profile=='demo' else 131072,'output':2000,'input':2000,'steps':3,'tool_result':1200,'top_k':5}
    if identity.get('context_config')!=wanted:raise ValueError('Server configuration differs from requested profile; no questions sent')


def export_run_log(events,report,target):
    cid=str(report['conversation_id']);uid=report['user_id']
    turns={r.get('turn_id') for r in report['rows']}
    # Untagged legacy receipts are attributable only by this run's unique turn IDs.
    selected=[e for e in events if str(e.get('conversation_id'))==cid and
        (e.get('user_id')==uid or (not e.get('user_id') and e.get('turn_id') in turns))]
    Path(target).write_text(''.join(json.dumps(e,ensure_ascii=False)+'\n' for e in selected),encoding='utf-8')
    return selected


def run(profile,base,output):
    from urllib.parse import urlencode,urlsplit
    if urlsplit(base).hostname not in ('127.0.0.1','localhost','::1'):raise ValueError('Use local server only')
    target=Path(output);target.mkdir(parents=True,exist_ok=False)
    cases=[json.loads(line) for line in CASES.read_text('utf-8').splitlines() if line]
    identity=json_request(base,'/api/workflow/identity')
    validate_profile(profile,identity)
    uid='ch07-eval-'+uuid4().hex;cid=None
    log=ROOT/'log/app.log';offset=log.stat().st_size if log.exists() else 0
    report={'profile':profile,'run_complete':False,'identity':identity,'expected_total':len(cases),
        'cases_sha256':sha256(CASES.read_bytes()).hexdigest(),'user_id':uid,'rows':[],'audits':[],'messages':[],'events':[]}
    report['source_git_sha']=subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip()
    report['source_files']={p.relative_to(ROOT).as_posix():sha256(p.read_bytes()).hexdigest()
        for p in sorted([*ROOT.glob('retailq/**/*.py'),*ROOT.glob('retailq/prompts/*.txt'),
                         ROOT/'scripts/evaluate_context.py',ROOT/'scripts/context_proof.py',ROOT/'requirements.lock'])}
    path=target/'report.json'
    for case in cases:
        started=time.time();body={'user_id':uid,'message':case['question']}
        if cid:body['conversation_id']=cid
        row={**case,'http_status':0,'terminal':None,'answer':'','author_review':None,'started_at':started}
        req=Request(base+'/api/chat/stream',data=json.dumps(body,ensure_ascii=False).encode('utf-8'),headers={'Content-Type':'application/json'})
        try:
            with urlopen(req,timeout=150) as response:row['http_status']=response.status;raw=response.read().decode('utf-8')
            row['raw_sse']=raw;events=[]
            for block in raw.replace('\r\n','\n').split('\n\n'):
                name=None;data=[]
                for line in block.splitlines():
                    if line.startswith('event:'):name=line[6:].strip()
                    elif line.startswith('data:'):data.append(line[5:].strip())
                if name and data:events.append((name,json.loads('\n'.join(data))))
            row['events']=events
            for name,value in events:
                if name=='meta':cid=value['conversation_id'];row['turn_id']=value['turn_id']
                if name=='token':row['answer']+=value['text']
                if name in ('done','paused','error'):row['terminal']=name
        except HTTPError as exc:row['http_status']=exc.code;row['error']=exc.read().decode('utf-8')
        row['finished_at']=time.time();report['rows'].append(row)
        if cid:
            audit=json_request(base,'/api/workflow/identity?'+urlencode({'conversation_id':cid,'user_id':uid}))['context_audit']
            report['audits'].append(audit)
        write(path,report)
        print(case['id'],row['terminal'],flush=True)
        if row['terminal']!='done':break
        # Poll only after the reply: permits background work without extending its response latency.
        if profile=='demo' and cid:
            deadline=time.monotonic()+35
            while True:
                with log.open('rb') as handle:handle.seek(offset);lines=handle.read().decode('utf-8').splitlines()
                context=[json.loads(line) for line in lines if line.startswith('{')]
                selected=[e for e in context if e.get('conversation_id')==cid and e.get('user_id')==uid]
                triggers=[e for e in selected if e.get('event')=='summary trigger']
                settled={e.get('batch_id') for e in selected if e.get('event') in ('summary done','summary fail','summary skip') and e.get('reason')!='local_inflight'}
                if all(e['batch_id'] in settled for e in triggers) or time.monotonic()>deadline:break
                time.sleep(.15)
    if cid:
        report['conversation_id']=str(cid)
        report['messages']=json_request(base,f'/api/conversations/{cid}/messages?'+urlencode({'user_id':uid}))['messages']
        for message in report['messages']:message['sha256']=content_hash(message['content'])
        report['audits'].append(json_request(base,'/api/workflow/identity?'+urlencode({'conversation_id':cid,'user_id':uid}))['context_audit'])
    if log.exists():
        with log.open('rb') as handle:handle.seek(offset);text=handle.read().decode('utf-8')
        entries=[json.loads(line) for line in text.splitlines() if line.startswith('{')]
        report['events']=export_run_log(entries,report,target/'app.log')
    report['run_complete']=len(report['rows'])==len(cases)
    report['summary']=summarize_report(report);write(path,report)
    return report


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__);sub=p.add_subparsers(dest='command',required=True)
    r=sub.add_parser('run');r.add_argument('--profile',choices=('default','demo'),required=True);r.add_argument('--base-url',required=True);r.add_argument('--output',required=True)
    r=sub.add_parser('review');r.add_argument('--report',required=True)
    a=p.parse_args(argv)
    if a.command=='run':report=run(a.profile,a.base_url,a.output)
    else:
        report=json.loads(Path(a.report).read_text('utf-8'))
        if report.get('cases_sha256')!=sha256(CASES.read_bytes()).hexdigest():print('frozen cases mismatch');return 1
    result=summarize_report(report);print(json.dumps(result,ensure_ascii=False));return {'pass':0,'fail':1,'pending':2}[result['status']]

if __name__=='__main__':raise SystemExit(main())
