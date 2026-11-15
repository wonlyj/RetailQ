"""Independent structural checks linking frozen input, SSE, SQL and checkpoint."""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
CASES=ROOT/'evals/ch07_conversation_cases.jsonl'


def content_hash(content):
    return sha256(json.dumps(content,ensure_ascii=False,sort_keys=True).encode('utf-8')).hexdigest()


def parse_sse(text):
    events=[]
    for block in text.replace('\r\n','\n').split('\n\n'):
        name=None;data=[]
        for line in block.splitlines():
            if line.startswith('event:'):name=line[6:].strip()
            elif line.startswith('data:'):data.append(line[5:].lstrip(' '))
        if name and data:events.append((name,json.loads('\n'.join(data))))
    return events


def valid_tool_graph(messages):
    pending=set()
    for message in messages:
        if pending and message['role']!='tool':return False
        if message['role']=='tool':
            call=message.get('tool_call_id')
            if call not in pending:return False
            pending.remove(call)
        calls=message.get('tool_calls',[])
        if calls:
            ids=[c['id'] for c in calls]
            if message['role']!='assistant' or len(set(ids))!=len(ids):return False
            pending.update(ids)
    return not pending


def verify_report(report):
    errors=[]
    try:
        from retailq.config import Settings
        from retailq.conversation_context.tokens import TokenEstimator
        estimator=TokenEstimator(Settings(_env_file=None,context_chinese_token_ratio=1.5,context_ascii_chars_per_token=3))
        cases=[json.loads(line) for line in CASES.read_text('utf-8').splitlines() if line]
        rows=report['rows'];profile=report['profile'];config=report['identity']['context_config']
        if (profile not in ('demo','default') or report['cases_sha256']!=sha256(CASES.read_bytes()).hexdigest()
                or not report['run_complete'] or report['expected_total']!=len(cases) or len(rows)!=len(cases)):
            errors.append('incomplete_or_unfrozen_run')
        if [(r['id'],r['question']) for r in rows]!=[(c['id'],c['question']) for c in cases]:errors.append('frozen_inputs')
        wanted={'window':18000 if profile=='demo' else 131072,'output':2000,'input':2000,'steps':3,'tool_result':1200,'top_k':5}
        if config!=wanted:errors.append('effective_config')
        b=report['identity']['initial_budget']
        if profile=='demo' and (b['history_tokens'],b['layer1_tokens'],b['layer2_tokens'])!=(5650,3954,1695):errors.append('initial_demo_budget')
        messages=report['messages'];audits=report['audits'];events=report['events'];cid=str(report['conversation_id'])
        if len(messages)!=2*len(rows) or len(audits)<len(rows):errors.append('missing_raw_or_round_audits')
        ids=[m['id'] for m in messages]
        if len(set(ids))!=len(ids) or [int(i) for i in ids]!=sorted(int(i) for i in ids):errors.append('raw_message_order')
        if any(m.get('sha256')!=content_hash(m['content']) for m in messages):errors.append('raw_hash')
        raw_by_id={m['id']:m for m in messages};seen_segments=[];last_anchors=(0,0)
        turn_users={r['turn_id']:int(messages[2*n]['id']) for n,r in enumerate(rows)}
        if len(turn_users)!=len(rows):errors.append('turn_identity')
        for n,row in enumerate(rows):
            flow=parse_sse(row['raw_sse'])
            if [[k,v] for k,v in flow]!=[list(e) for e in row['events']]:errors.append('sse_receipt_mismatch')
            meta=[v for k,v in flow if k=='meta'];done=[v for k,v in flow if k=='done']
            text=''.join(v['text'] for k,v in flow if k=='token')
            if (row['http_status']!=200 or row['terminal']!='done' or len(meta)!=1 or len(done)!=1
                    or str(meta[0]['conversation_id'])!=cid or meta[0]['turn_id']!=row['turn_id']
                    or not text or text!=row['answer'] or any(k in ('error','paused') for k,_ in flow)):
                errors.append('turn_failed_or_sse_answer')
            user,answer=messages[2*n:2*n+2]
            if ((user['role'],answer['role'])!=('user','assistant') or user['content']!=row['question']
                    or answer['content']!=row['answer'] or user['turn_id']!=row['turn_id'] or answer['turn_id']!=row['turn_id']):
                errors.append('sql_sse_original_binding')
            audit=audits[n]
            if (audit['turn_id']!=row['turn_id'] or audit['raw_question']!=row['question']
                    or audit['user_message_id']!=int(user['id']) or audit['final_message_id']!=int(answer['id'])):
                errors.append('round_audit_identity')
            checkpoint=audit['checkpoint'];entries=checkpoint['messages'];cp_ids=[m['id'] for m in entries]
            cp_hashes={m['id']:m['sha256'] for m in entries}
            expected=['message:'+m['id'] for m in messages[:2*n+2]]
            raw_order=[i for i in cp_ids if i.startswith('message:')]
            if (not checkpoint['id'] or len(cp_ids)!=len(set(cp_ids)) or raw_order!=expected
                    or any(cp_hashes.get('message:'+m['id'])!=m['sha256'] for m in messages[:2*n+2])):
                errors.append('checkpoint_raw_history_order')
            # Every completed tool request belongs between its user and final answer.
            for index,entry in enumerate(entries):
                parts=entry['id'].split(':',3)
                if len(parts)==4 and parts[0]=='turn' and parts[2]=='call':
                    tid=parts[1];result_id=f'turn:{tid}:result:{parts[3]}'
                    owner=next((i for i,r in enumerate(rows[:n+1]) if r['turn_id']==tid),None)
                    if owner is None or result_id not in cp_ids:errors.append('checkpoint_tool_pair');continue
                    u='message:'+messages[2*owner]['id'];a='message:'+messages[2*owner+1]['id']
                    if not cp_ids.index(u)<index<cp_ids.index(result_id)<cp_ids.index(a):errors.append('checkpoint_tool_order')
            history=[e for e in events if e.get('event')=='history_ctx' and e.get('turn_id')==row['turn_id']]
            if Counter(e.get('stage') for e in history)!=Counter({'resolve':1,'intent':1}):errors.append('missing_history_stages')
            snapshots={e['snapshot_id'] for e in history}
            if len(snapshots)!=1 or not all(snapshots):errors.append('history_snapshot')
            main=[e for e in events if e.get('event')=='model_ctx' and e.get('turn_id')==row['turn_id']]
            nodes=Counter(v['node'] for k,v in flow if k=='workflow' and v['phase']=='enter')
            if Counter(e['stage'] for e in main)!=Counter({k:v for k,v in {'agent_decision':nodes['agent_decide'],'agent_answer':nodes['answer']}.items() if v}):
                errors.append('missing_agent_invocations')
            if any(e['snapshot_id'] not in snapshots for e in main):errors.append('agent_snapshot')
            for event in [*history,*main]:
                wire=event['messages'];tools=event['tools'];budget=event['budget']
                if event['window_message_count']!=len(wire) or event['history_message_count']!=len(event['sliding_messages']):errors.append('window_counts')
                if (not wire or wire[0]['role']!='system' or sum(m['role']=='system' for m in wire)!=1
                        or not valid_tool_graph(wire) or (event['event']=='model_ctx' and not tools)):
                    errors.append('wire_protocol')
                data_messages=[m for m in wire if (m.get('content') or '').startswith('[context_data]')]
                if len(data_messages)!=1:errors.append('combined_data_block');continue
                data=json.loads(data_messages[0]['content'].split('\n',1)[1]);qindex=data['current_question_index']
                injected=event['summaries']
                expected_summary='\n'.join(f"第{s['segment_no']}段：{s['content']}" for s in injected if s['content'])
                if data['summaries']!=expected_summary or audit['summaries'][:len(injected)]!=injected:
                    errors.append('summary_injection')
                if n and len(injected)<len(audits[n-1]['summaries']):errors.append('prior_summary_not_injected')
                if (event['summary_upto_msg_id'] or 0)!=(injected[-1]['upto_msg_id'] if injected else 0):errors.append('injection_coverage')
                question=row['question'] if event['stage']=='resolve' else audit['resolved_question']
                if wire[qindex]['role']!='user' or wire[qindex]['content']!=question:errors.append('current_question_binding')
                if event['estimator']!={'context_chinese_token_ratio':1.5,'context_ascii_chars_per_token':3}:errors.append('uncalibrated_estimator')
                cost=estimator.wire(wire,tools)
                if cost!=event['input_tokens_estimate'] or cost+budget['breakdown']['output']+budget['breakdown']['safety']>budget['window_tokens']:
                    errors.append('wire_token_estimate_or_overflow')
                if budget['window_tokens']!=config['window'] or budget['breakdown']['output']>config['output']:errors.append('wire_budget_identity')
                l1=event['layer1_from_msg_id'];sliding={m['data']['id']:m for m in event['sliding_messages']}
                needed=['message:'+m['id'] for m in messages[:2*n] if int(m['id'])>=l1]
                if any(key not in sliding for key in needed):errors.append('missing_recent_originals')
                for key,item in sliding.items():
                    content=item['data']['content'];raw=raw_by_id.get(key.removeprefix('message:')) if key.startswith('message:') else None
                    flags=item['data'].get('additional_kwargs',{})
                    if raw is not None:
                        expected_text=raw['content']
                        if raw['role']=='assistant' and int(raw['id'])<l1 and len(expected_text)>60:expected_text=expected_text[:60]+'…[已截短]'
                        if content!=expected_text:errors.append('history_original_or_rule')
                    elif flags.get('context_action_event') and cp_hashes.get(key)!=content_hash(content):errors.append('action_fact_truncated')
            upto=audit['summary_upto_msg_id'] or 0;l1=audit['layer1_from_msg_id']
            if upto<last_anchors[0] or l1<last_anchors[1] or upto>=l1:errors.append('anchor_monotonic')
            last_anchors=(upto,l1)
            segments=audit['summaries']
            if len(segments)<len(seen_segments) or segments[:len(seen_segments)]!=seen_segments:errors.append('summary_rewritten_or_removed')
            if [s['segment_no'] for s in segments]!=list(range(1,len(segments)+1)):errors.append('segment_sequence')
            previous_end=None
            for segment in segments:
                start,end=segment['from_msg_id'],segment['upto_msg_id']
                if str(start) not in raw_by_id or str(end) not in raw_by_id or not start<=end<l1:errors.append('coverage_boundary');continue
                index=ids.index(str(start))
                if raw_by_id[str(start)]['role']!='user' or raw_by_id[str(end)]['role']!='assistant':errors.append('coverage_whole_turn')
                if previous_end is not None and ids.index(str(previous_end))+1!=index:errors.append('coverage_gap')
                if previous_end is None and index!=0:errors.append('coverage_start')
                previous_end=end
            if upto!=(segments[-1]['upto_msg_id'] if segments else 0):errors.append('summary_anchor')
            seen_segments=segments
        final=audits[-1]
        if final['summaries'][:len(seen_segments)]!=seen_segments:errors.append('final_summary_removed')
        if final['checkpoint']!=audits[len(rows)-1]['checkpoint']:errors.append('final_checkpoint_changed')
        if ((final['summary_upto_msg_id'] or 0)<last_anchors[0] or final['layer1_from_msg_id']<last_anchors[1]
                or (final['summary_upto_msg_id'] or 0)>=final['layer1_from_msg_id']):errors.append('final_anchors')
        final_segments=final['summaries']
        if [s['segment_no'] for s in final_segments]!=list(range(1,len(final_segments)+1)):errors.append('final_segment_sequence')
        previous=None
        for segment in final_segments:
            start,end=segment['from_msg_id'],segment['upto_msg_id']
            if str(start) not in raw_by_id or str(end) not in raw_by_id or not start<=end<final['layer1_from_msg_id']:
                errors.append('final_coverage');continue
            index=ids.index(str(start))
            if raw_by_id[str(start)]['role']!='user' or raw_by_id[str(end)]['role']!='assistant':errors.append('final_whole_turn')
            if index!=(ids.index(str(previous))+1 if previous is not None else 0):errors.append('final_coverage_gap')
            previous=end
        if (final['summary_upto_msg_id'] or 0)!=(previous or 0):errors.append('final_summary_anchor')
        main=[e for e in events if e.get('event')=='model_ctx']
        if not main:errors.append('missing_model_ctx')
        prefixes={content_hash({'system':e['messages'][0],'tools':e['tools']}) for e in main}
        if len(prefixes)!=1:errors.append('variable_agent_prefix')
        demotes=[e for e in events if e.get('event')=='context demote']
        if profile=='default':
            if final['summaries'] or demotes:errors.append('default_compressed')
        else:
            done=[e for e in events if e.get('event')=='summary done']
            if len(final['summaries'])<2 or len(done)<2 or not demotes:errors.append('missing_cascade')
            for trigger in (e for e in events if e.get('event')=='summary trigger'):
                if trigger['layer2_tokens']<=trigger['layer2_budget']:errors.append('summary_under_budget')
            triggers={e['batch_id']:e for e in events if e.get('event')=='summary trigger'}
            for event in done:
                segment=next((s for s in final_segments if s['segment_no']==event['segment_no']),None)
                trigger=triggers.get(event['batch_id'])
                if (segment is None or trigger is None or event['summary']!=segment['content']
                        or (event['from_msg_id'],event['upto_msg_id'])!=(segment['from_msg_id'],segment['upto_msg_id'])
                        or (trigger['from_msg_id'],trigger['upto_msg_id'])!=(segment['from_msg_id'],segment['upto_msg_id'])):
                    errors.append('summary_lifecycle_binding')
            if '1001' not in rows[-1]['answer']:errors.append('earliest_order_recall')
    except (KeyError,TypeError,ValueError,IndexError,AttributeError):errors.append('missing_or_invalid_receipt')
    return {'status':'fail' if errors else 'pass','errors':sorted(set(errors))}


def main(argv=None):
    parser=argparse.ArgumentParser();parser.add_argument('--report',required=True);args=parser.parse_args(argv)
    result=verify_report(json.loads(Path(args.report).read_text('utf-8')));print(json.dumps(result,ensure_ascii=False))
    return 0 if result['status']=='pass' else 1

if __name__=='__main__':raise SystemExit(main())
