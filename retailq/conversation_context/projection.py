"""Pure three-layer projection. Persistent messages are never edited."""
from hashlib import sha256
import json

from langchain_core.messages import AIMessage,ToolMessage,trim_messages

from retailq.conversation_context.contracts import ContextProjection,SummaryBatch


TERMINAL = frozenset(('completed','limited','failed','interrupted','cancelled'))


def render_summaries(summaries):
    return '\n'.join(f'第{s.segment_no}段：{s.content}' for s in summaries if s.content)


def compact_turn(turn):
    result = []
    for message in turn.messages:
        if isinstance(message,ToolMessage):
            if len(message.content)<=240:
                result.append(message.model_copy())
                continue
            status='unknown'
            try:
                data=json.loads(message.content)
                status='success' if data.get('ok') is True else 'failed' if data.get('ok') is False else 'unknown'
            except (ValueError,AttributeError,TypeError):
                pass
            result.append(message.model_copy(update={'content':f'[历史工具结果 tool={message.name or "unknown"} call={message.tool_call_id} status={status}]'}))
        elif isinstance(message,AIMessage) and not message.tool_calls and len(message.content)>60:
            result.append(message.model_copy(update={'content':message.content[:60]+'…[已截短]'}))
        else:
            result.append(message.model_copy())
    return tuple(result)


def keep_whole_turns(turns,limit,estimator,*,compressed=False):
    if not turns or limit<=0:
        return []
    parts=[compact_turn(t) if compressed else t.messages for t in turns]
    flat=[m for part in parts for m in part]
    trimmed=trim_messages(flat,max_tokens=limit,token_counter=estimator.messages,strategy='last',
                          allow_partial=False,start_on='human')
    ids={m.id for m in trimmed}
    start=next((i for i,part in enumerate(parts) if part and all(m.id in ids for m in part)),len(parts))
    kept=list(turns[start:])
    while kept and estimator.messages([m for t in kept for m in (compact_turn(t) if compressed else t.messages)])>limit:
        kept.pop(0)
    return kept


def project_layers(snapshot,budget,*,current,estimator):
    current_id=next((int(m.id.split(':')[1]) for m in current if m.type=='human' and m.id and m.id.startswith('message:')),None)
    if current_id is None:
        raise ValueError('a current raw user message with persistent ID is required')
    historical=[t for t in snapshot.turns if t.user_message_id<current_id and t.status in TERMINAL]
    layer1_from=snapshot.layer1_from_msg_id or (historical[0].user_message_id if historical else current_id)
    candidates=[t for t in historical if t.user_message_id>=layer1_from]
    layer1=keep_whole_turns(candidates,budget.layer1_tokens,estimator)
    if len(layer1)<len(candidates):
        layer1_from=layer1[0].user_message_id if layer1 else current_id
    layer2=[t for t in historical if (snapshot.summary_upto_msg_id or 0)<t.user_message_id<layer1_from]
    layer2_all=tuple(m for t in layer2 for m in compact_turn(t))
    cost2=estimator.messages(layer2_all)
    batch=None
    identity=f'{snapshot.conversation_id}:{snapshot.summary_upto_msg_id}:{layer1_from}:{current_id}:'+render_summaries(snapshot.summaries)
    snapshot_id=sha256(identity.encode('utf-8')).hexdigest()
    if layer2 and cost2>budget.layer2_tokens:
        last=layer2[-1]
        batch=SummaryBatch(snapshot_id,snapshot.conversation_id,snapshot.user_id,snapshot.summary_upto_msg_id,
            layer2[0].user_message_id,last.final_message_id or last.user_message_id,layer1_from,
            tuple(m.model_copy(deep=True) for t in layer2 for m in t.messages),snapshot.summaries,
            estimator.messages([m for t in layer2 for m in t.messages]),cost2,budget.layer2_tokens)
    layer1_messages=tuple(m.model_copy() for t in layer1 for m in t.messages)
    spare=max(0,budget.history_tokens-estimator.messages(layer1_messages))
    sent_layer2=keep_whole_turns(layer2,spare,estimator,compressed=True)
    sent_ids={t.user_message_id for t in sent_layer2}
    omitted=tuple((t.user_message_id,t.final_message_id or t.user_message_id) for t in layer2 if t.user_message_id not in sent_ids)
    return ContextProjection(snapshot_id,budget,snapshot.summaries,
        tuple(m for t in sent_layer2 for m in compact_turn(t)),layer1_messages,tuple(m.model_copy() for m in current),
        omitted,batch,layer1_from,snapshot.summary_upto_msg_id)
