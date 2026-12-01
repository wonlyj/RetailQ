from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import pytest


def fixture_run(root):
    root.mkdir(parents=True,exist_ok=True)
    sources=['retailq/tools/engine.py','retailq/workflow/ticket_steps.py','retailq/workflow/agent.py']
    (root/'manifest.json').write_text(json.dumps({'mode':'controlled','source_hashes':{
        p:sha256(Path(p).read_bytes()).hexdigest() for p in sources}}))
    (root/'processes.json').write_text(json.dumps({'app_before':100,'app_after':100,
        'logistics_before':200,'logistics_after':201,'after_sales':300}))
    tools={'A1':'query_store_hours','A2-logistics':'query_logistics','A2-warranty':'query_warranty',
        'A2-return':'query_return_progress','A3':'query_delivery_service_hours','A4':'create_ticket',
        'A5':'create_ticket','A6-read':'chapter_timeout_read','A6-write':'create_ticket'}
    for n,(case,name) in enumerate(tools.items(),1):
        cid=1000+n;call='call-'+case;number='T20261116001'
        events=[('meta',{'conversation_id':cid,'turn_id':'a'*32})]
        audit={'conversation_id':cid,'tool_call_id':call,'tool_name':name,'tool_source':'builtin',
            'mcp_server':None,'status':'成功','retry_count':0,'duration_ms':20,
            'arguments':{'description':'杯子破损','ticket_type':'售后'}}
        if case in ('A2-logistics','A2-warranty','A2-return','A3'):
            audit.update(tool_source='mcp',mcp_server='logistics' if case in ('A2-logistics','A3') else 'after_sales')
        if case in ('A4','A5','A6-write'):
            events.append(('ticket_preview',{'conversation_id':cid,'turn_id':'a'*32,'interrupt_id':'preview-'+case,
                'tool_call_id':call,'description':'杯子破损','ticket_type':'售后'}))
            (root/(case+'.resume.json')).write_text(json.dumps({'interrupt_id':'preview-'+case,'cancel':case=='A5','confirm':case!='A5'}))
        if case=='A5':audit['status']='权限拒绝'
        if case.startswith('A6'):
            audit.update(status='超时',retry_count=1 if case=='A6-read' else 0,duration_ms=300)
        events.extend([('tool_status',{'tool_call_id':call,'name':name,'status':'completed' if audit['status']=='成功' else 'failed'}),
                       ('token',{'text':'工单号：'+number if case=='A4' else '演示或取消'}),('done',{})])
        raw=''.join('event: '+kind+'\ndata: '+json.dumps(data,ensure_ascii=False)+'\n\n' for kind,data in events)
        (root/(case+'.sse')).write_text(raw,encoding='utf-8')
        (root/(case+'.json')).write_text(json.dumps({'conversation_id':cid,'event_files':[case+'.sse'],
            'tickets':[{'conversation_id':cid,'ticket_no':number}] if case in ('A4','A6-write') else [],'audits':[audit]}))
    (root/'A4-clarify.sse').write_text('event: token\ndata: {"text":"请描述具体问题"}\n\nevent: done\ndata: {}\n\n',encoding='utf-8')
    (root/'counters.json').write_text('{"read_attempts":2,"write_attempts":1}')


def test_complete_evidence_passes_and_no_report_boolean_can_substitute(tmp_path):
    from scripts.ch08_proof import verify_run
    fixture_run(tmp_path)
    assert verify_run(tmp_path)==[]
    (tmp_path/'A4.json').unlink()
    (tmp_path/'report.json').write_text('{"ok":true}')
    assert verify_run(tmp_path)


@pytest.mark.parametrize('mutation',['mcp_source','cancel_audit','write_retry','pid','ticket_number','counter'])
def test_proof_rejects_tampered_or_missing_cross_component_evidence(tmp_path,mutation):
    from scripts.ch08_proof import verify_run
    fixture_run(tmp_path)
    target={'mcp_source':'A2-logistics.json','cancel_audit':'A5.json','write_retry':'A6-write.json',
            'pid':'processes.json','ticket_number':'A4.json','counter':'counters.json'}[mutation]
    path=tmp_path/target;data=json.loads(path.read_text())
    if mutation=='mcp_source':data['audits'][0]['tool_source']='builtin'
    elif mutation=='cancel_audit':data['audits']=[]
    elif mutation=='write_retry':data['audits'][0]['retry_count']=1
    elif mutation=='pid':data['app_after']=999
    elif mutation=='ticket_number':data['tickets'][0]['ticket_no']='TFAKE'
    else:data['write_attempts']=2
    path.write_text(json.dumps(data))
    assert verify_run(tmp_path)
