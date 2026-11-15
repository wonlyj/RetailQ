from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path


def fixture_report():
    from scripts.context_proof import content_hash
    from retailq.config import Settings
    from retailq.conversation_context.tokens import TokenEstimator
    source=Path('evals/ch07_conversation_cases.jsonl')
    cases=[json.loads(line) for line in source.read_text('utf-8').splitlines()]
    estimator=TokenEstimator(Settings(_env_file=None))
    rows=[];messages=[];audits=[];events=[];segments=[]
    for n,case in enumerate(cases,1):
        tid=f'{n:032x}';answer='订单1001物流尚未解决。' if n==len(cases) else f'答复{n}'
        flow=[('meta',{'conversation_id':1,'turn_id':tid})]
        flow += [('workflow',{'node':node,'phase':'enter','turn_id':tid}) for node in ('resolve','intent','agent_decide','answer')]
        flow += [('token',{'text':answer}),('done',{'finish_reason':'stop'})]
        sse=''.join('event: '+name+'\ndata: '+json.dumps(data,ensure_ascii=False)+'\n\n' for name,data in flow)
        rows.append({**case,'turn_id':tid,'http_status':200,'terminal':'done','answer':answer,'events':flow,'raw_sse':sse,
            'author_review':{'pass':True,'note':'synthetic protocol fixture'}})
        for mid,role,content in ((2*n-1,'user',case['question']),(2*n,'assistant',answer)):
            messages.append({'id':str(mid),'role':role,'content':content,'turn_id':tid,'sha256':content_hash(content)})
        if n in (2,3):
            k=n-1;segments.append({'segment_no':k,'from_msg_id':k*2-1,'upto_msg_id':k*2,'content':'订单1001物流尚未解决。','input_tokens_estimate':100,'output_tokens_estimate':30})
            events.extend([{'event':'context demote','conversation_id':1,'to':k*2+1},
                {'event':'summary trigger','conversation_id':1,'batch_id':f'snap-{n}','from_msg_id':k*2-1,'upto_msg_id':k*2,'layer2_tokens':1700,'layer2_budget':1695},
                {'event':'summary done','conversation_id':1,'batch_id':f'snap-{n}','segment_no':k,
                    'from_msg_id':k*2-1,'upto_msg_id':k*2,'summary':segments[-1]['content']}])
        upto=segments[-1]['upto_msg_id'] if segments else None;l1=(upto or 0)+1
        checkpoint={'id':f'checkpoint-{n}','messages':[{'id':'message:'+m['id'],'type':'human' if m['role']=='user' else 'ai','sha256':m['sha256']} for m in messages]}
        audits.append({'turn_id':tid,'raw_question':case['question'],'resolved_question':case['question'],
            'user_message_id':2*n-1,'final_message_id':2*n,'summary_upto_msg_id':upto,'layer1_from_msg_id':l1,
            'summaries':deepcopy(segments),'checkpoint':checkpoint})
        history=[m for m in messages[:-2] if int(m['id'])>(upto or 0)]
        sliding=[{'type':'human' if m['role']=='user' else 'ai','data':{'id':'message:'+m['id'],'content':m['content'],'additional_kwargs':{}}} for m in history]
        for stage,event in (('resolve','history_ctx'),('intent','history_ctx'),('agent_decision','model_ctx'),('agent_answer','model_ctx')):
            tools=[{'type':'function','function':{'name':'query_order'}}] if event=='model_ctx' else []
            data={'current_question_index':1+len(history),'summaries':'\n'.join(f"第{x['segment_no']}段：{x['content']}" for x in segments)}
            wire=[{'role':'system','content':'fixed agent' if event=='model_ctx' else stage},
                *[{'role':m['role'],'content':m['content']} for m in history],{'role':'user','content':case['question']},
                {'role':'user','content':'[context_data]\n'+json.dumps(data,ensure_ascii=False)}]
            events.append({'event':event,'conversation_id':1,'turn_id':tid,'stage':stage,'snapshot_id':f'snap-{n}',
                'input_tokens_estimate':estimator.wire(wire,tools),'messages':wire,'tools':tools,'sliding_messages':sliding,
                'history_message_count':len(history),'window_message_count':len(wire),'summaries':deepcopy(segments),
                'layer1_from_msg_id':l1,'summary_upto_msg_id':upto,
                'estimator':{'context_chinese_token_ratio':1.5,'context_ascii_chars_per_token':3},
                'budget':{'window_tokens':18000,'breakdown':{'output':2000,'safety':300}}})
    return {'profile':'demo','run_complete':True,'expected_total':len(cases),'cases_sha256':sha256(source.read_bytes()).hexdigest(),
        'conversation_id':'1','rows':rows,'messages':messages,'audits':audits,'events':events,
        'identity':{'context_config':{'window':18000,'output':2000,'input':2000,'steps':3,'tool_result':1200,'top_k':5},
        'initial_budget':{'history_tokens':5650,'layer1_tokens':3954,'layer2_tokens':1695}}}


def test_http_success_without_context_proof_never_passes():
    from scripts.context_proof import verify_report
    assert verify_report({'rows':[{'http_status':200}]*32})['status']=='fail'


def test_proof_requires_summary_raw_hash_checkpoint_and_correct_recall():
    from scripts.context_proof import verify_report
    good=fixture_report();assert verify_report(good)['status']=='pass'
    for mutate in (lambda r:r['audits'][-1].update(summaries=[]),lambda r:r['messages'][0].pop('sha256'),
        lambda r:r['audits'][-1]['checkpoint'].update(messages=[]),lambda r:r['rows'][-1].update(answer='订单1002已退款。')):
        bad=deepcopy(good);mutate(bad);assert verify_report(bad)['status']=='fail'
    changed=deepcopy(good);changed['audits'][-1]['summaries'][0]['content']='被改写'
    assert verify_report(changed)['status']=='fail'


def test_proof_rejects_missing_model_or_stages_or_per_turn_audit_and_reordered_originals():
    from scripts.context_proof import verify_report
    good=fixture_report()
    mutations=[lambda r:r.update(events=[e for e in r['events'] if e['event']!='model_ctx']),
        lambda r:r.update(events=[e for e in r['events'] if e.get('stage')!='resolve']),
        lambda r:r.update(audits=r['audits'][-1:]),lambda r:r['messages'].reverse(),
        lambda r:r['messages'][0].update(content='原文'),lambda r:r['audits'][-1]['summaries'].pop(0),
        lambda r:r['events'][-1].update(snapshot_id='wrong-snapshot')]
    for mutate in mutations:
        bad=deepcopy(good);mutate(bad);assert verify_report(bad)['status']=='fail'


def test_review_needs_explicit_semantic_verdict():
    from scripts.evaluate_context import summarize_report
    r=fixture_report();r['rows'][0]['author_review']=None
    assert summarize_report(r)['status']=='pending'
    r['rows'][0]['author_review']={'pass':False,'note':'wrong fact'}
    assert summarize_report(r)['status']=='fail'


def test_final_async_append_and_injected_summary_are_checked_too():
    from scripts.context_proof import verify_report
    bad=fixture_report();bad['audits'].append(deepcopy(bad['audits'][-1]));bad['audits'][-1]['summaries'].append(
        {'segment_no':3,'from_msg_id':999,'upto_msg_id':1000,'content':'fake'})
    assert verify_report(bad)['status']=='fail'
    bad=fixture_report();event=bad['events'][-1];message=event['messages'][-1]
    data=json.loads(message['content'].split('\n',1)[1]);data['summaries']=''
    message['content']='[context_data]\n'+json.dumps(data,ensure_ascii=False)
    from retailq.conversation_context.tokens import TokenEstimator
    from retailq.config import Settings
    event['input_tokens_estimate']=TokenEstimator(Settings(_env_file=None)).wire(event['messages'],event['tools'])
    assert verify_report(bad)['status']=='fail'


def test_capture_validates_effective_profile_before_sending_questions():
    from scripts.evaluate_context import validate_profile
    import pytest
    with pytest.raises(ValueError):validate_profile('demo',{'context_config':{'window':8192}})
    validate_profile('demo',fixture_report()['identity'])


def test_export_filters_interleaved_other_conversation_before_writing(tmp_path):
    from scripts.evaluate_context import export_run_log
    events=[{'event':'history_ctx','conversation_id':1,'turn_id':'own','user_id':'owner','content':'我的原文'},
        {'event':'history_ctx','conversation_id':2,'turn_id':'other','user_id':'stranger','content':'其他用户手机号'},
        {'event':'summary trigger','conversation_id':1,'batch_id':'batch','user_id':'owner'},
        {'event':'summary done','conversation_id':1,'batch_id':'batch','user_id':'owner'},
        {'event':'model_ctx','conversation_id':1,'turn_id':'other-db','user_id':'stranger','content':'同编号他库原话'}]
    target=tmp_path/'app.log'
    report={'conversation_id':'1','user_id':'owner','rows':[{'turn_id':'own'}]}
    selected=export_run_log(events,report,target)
    assert len(selected)==3
    text=target.read_text('utf-8');assert '我的原文' in text and '其他用户' not in text and '他库原话' not in text
