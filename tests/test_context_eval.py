from copy import deepcopy


def fixture_report():
    from scripts.context_proof import content_hash
    rows=[{'id':f'C{n:02d}','turn_id':str(n),'http_status':200,'terminal':'done','answer':'订单1001物流尚未解决。',
           'author_review':{'pass':True,'note':'synthetic fixture'}} for n in range(1,33)]
    messages=[{'id':str(n),'role':'user' if n%2 else 'assistant','content':'原文'} for n in range(1,65)]
    for m in messages:m['sha256']=content_hash(m['content'])
    checkpoint={'id':'checkpoint','messages':[{'id':'message:'+m['id'],'sha256':m['sha256']} for m in messages]}
    events=[{'event':'history_ctx','turn_id':r['turn_id'],'input_tokens_estimate':10,
        'budget':{'window_tokens':18000,'breakdown':{'output':2000,'safety':300}}} for r in rows]
    events +=[{'event':'context demote'},{'event':'summary done','segment_no':1},{'event':'summary done','segment_no':2}]
    segments=[{'segment_no':n,'from_msg_id':n*2-1,'upto_msg_id':n*2,'content':'订单1001物流尚未解决。'} for n in (1,2)]
    audit={'summary_upto_msg_id':4,'layer1_from_msg_id':5,'summaries':segments,'checkpoint':checkpoint}
    return {'profile':'demo','run_complete':True,'expected_total':32,'rows':rows,'messages':messages,'audits':[audit],
        'events':events,'identity':{'context_config':{'window':18000,'output':2000,'input':2000,'steps':3,'tool_result':1200,'top_k':5},
        'initial_budget':{'history_tokens':5650,'layer1_tokens':3954,'layer2_tokens':1695}}}


def test_http_success_without_context_proof_never_passes():
    from scripts.context_proof import verify_report
    assert verify_report({'rows':[{'http_status':200}]*32})['status']=='fail'


def test_proof_requires_summary_raw_hash_checkpoint_and_correct_recall():
    from scripts.context_proof import verify_report
    good=fixture_report();assert verify_report(good)['status']=='pass'
    for mutate in (lambda r:r['audits'][0].update(summaries=[]),
        lambda r:r['messages'][0].pop('sha256'),lambda r:r['audits'][0]['checkpoint'].update(messages=[]),
        lambda r:r['rows'][-1].update(answer='订单1002已退款。')):
        bad=deepcopy(good);mutate(bad);assert verify_report(bad)['status']=='fail'
    changed=deepcopy(good);changed['audits'].append(deepcopy(changed['audits'][0]));changed['audits'][-1]['summaries'][0]['content']='被改写'
    assert verify_report(changed)['status']=='fail'


def test_review_needs_explicit_semantic_verdict():
    from scripts.evaluate_context import summarize_report
    r=fixture_report();r['rows'][0]['author_review']=None
    assert summarize_report(r)['status']=='pending'
    r['rows'][0]['author_review']={'pass':False,'note':'wrong fact'}
    assert summarize_report(r)['status']=='fail'


def test_capture_validates_effective_profile_before_sending_questions():
    from scripts.evaluate_context import validate_profile
    import pytest
    with pytest.raises(ValueError):validate_profile('demo',{'context_config':{'window':8192}})
    validate_profile('demo',fixture_report()['identity'])
