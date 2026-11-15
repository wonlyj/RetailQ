from dataclasses import replace

from langchain_core.messages import AIMessage,HumanMessage,ToolMessage

from retailq.config import Settings
from retailq.conversation_context.contracts import ContextSnapshot,ContextTurn,SummarySegment
from retailq.conversation_context.tokens import TokenEstimator,calculate_budget


def make_turn(n, *, answer='客服答复'*90, result='结果'*250):
    user_id=n*10+1
    call_id=f'call-{n}'
    return ContextTurn(f'turn-{n}',user_id,user_id+1,(
        HumanMessage(content=f'用户原话订单00123😀第{n}轮',id=f'message:{user_id}'),
        AIMessage(content='',tool_calls=[{'id':call_id,'name':'query_order','args':{'order_id':'00123'}}],id=f'turn:{n}:call'),
        ToolMessage(content=result,tool_call_id=call_id,name='query_order',id=f'turn:{n}:result'),
        AIMessage(content=answer,id=f'message:{user_id+1}')), 'completed')


def test_layer2_preserves_user_and_pairs_but_layer1_keeps_every_character():
    from retailq.conversation_context.projection import project_layers
    settings=Settings(_env_file=None,context_window_tokens=18000)
    estimator=TokenEstimator(settings)
    first,second=make_turn(0),make_turn(1)
    snapshot=ContextSnapshot(1,'owner',None,11,(),(first,second))
    current=(HumanMessage(content='当前原话',id='message:21'),)
    projection=project_layers(snapshot,calculate_budget(settings,static_prefix_tokens=0),current=current,estimator=estimator)
    assert projection.layer2_messages[0].content == '用户原话订单00123😀第0轮'
    assert projection.layer2_messages[-1].content.startswith(first.messages[-1].content[:60])
    assert first.messages[-1].content[60:70] not in projection.layer2_messages[-1].content[60:]
    assert projection.layer2_messages[1].tool_calls[0]['id'] == projection.layer2_messages[2].tool_call_id
    assert '\n' not in projection.layer2_messages[2].content and 'query_order' in projection.layer2_messages[2].content
    assert len(projection.layer2_messages[2].content) < 160
    assert [m.content for m in projection.layer1_messages] == [m.content for m in second.messages]
    assert first.messages[2].content == '结果'*250


def test_tokens_not_message_count_drive_layer1_demotion():
    from retailq.conversation_context.projection import project_layers
    settings=Settings(_env_file=None,context_window_tokens=18000)
    estimator=TokenEstimator(settings)
    budget=calculate_budget(settings,static_prefix_tokens=0)
    small=ContextSnapshot(1,'owner',None,1,(),(make_turn(0,answer='短答',result='短回执'),make_turn(1,answer='短答',result='短回执')))
    large=replace(small,turns=(make_turn(0,result='大'*4000),make_turn(1,answer='短答',result='短回执')))
    current=(HumanMessage(content='下一问',id='message:21'),)
    assert project_layers(small,budget,current=current,estimator=estimator).layer1_from_msg_id == 1
    assert project_layers(large,budget,current=current,estimator=estimator).layer1_from_msg_id == 11


def test_small_layer2_tool_receipt_keeps_original_fact():
    from retailq.conversation_context.projection import compact_turn
    content='{"ok":true,"data":{"order_id":"00123","status":"待发货"}}'
    turn=make_turn(0,result=content)
    assert compact_turn(turn)[2].content==content


def test_summary_trigger_is_strictly_over_budget_and_freezes_complete_range():
    from retailq.conversation_context.projection import project_layers
    settings=Settings(_env_file=None,context_window_tokens=18000)
    estimator=TokenEstimator(settings)
    snapshot=ContextSnapshot(1,'owner',None,11,(),(make_turn(0),make_turn(1,answer='短答',result='短回执')))
    current=(HumanMessage(content='当前问题',id='message:21'),)
    budget=calculate_budget(settings,static_prefix_tokens=0)
    preview=project_layers(snapshot,budget,current=current,estimator=estimator)
    cost=estimator.messages(preview.layer2_messages)
    assert project_layers(snapshot,replace(budget,layer2_tokens=cost),current=current,estimator=estimator).summary_batch is None
    batch=project_layers(snapshot,replace(budget,layer2_tokens=cost-1),current=current,estimator=estimator).summary_batch
    assert (batch.from_msg_id,batch.upto_msg_id,batch.captured_layer1_from_msg_id) == (1,2,11)
    assert batch.messages[2].content == '结果'*250


def test_pending_omission_only_changes_projection_and_never_summary_coverage():
    from retailq.conversation_context.projection import project_layers
    settings=Settings(_env_file=None,context_window_tokens=18000)
    estimator=TokenEstimator(settings)
    turns=tuple(make_turn(n) for n in range(10))
    snapshot=ContextSnapshot(1,'owner',None,91,(),turns)
    budget=replace(calculate_budget(settings,static_prefix_tokens=0),history_tokens=500,layer1_tokens=450,layer2_tokens=50)
    current=(HumanMessage(content='当前原话完整保留',id='message:101'),)
    projection=project_layers(snapshot,budget,current=current,estimator=estimator)
    assert projection.pending_omitted
    assert estimator.messages([*projection.layer2_messages,*projection.layer1_messages]) <= 500
    assert projection.current_messages == current and snapshot.summary_upto_msg_id is None
    assert len(snapshot.turns)==10


def test_default_24_typical_turns_never_demote_or_summarize():
    from retailq.conversation_context.projection import project_layers
    settings=Settings(_env_file=None)
    estimator=TokenEstimator(settings)
    snapshot=ContextSnapshot(1,'owner',None,1,(),tuple(make_turn(n) for n in range(24)))
    projection=project_layers(snapshot,calculate_budget(settings,static_prefix_tokens=0),
        current=(HumanMessage(content='下一问',id='message:241'),),estimator=estimator)
    assert projection.layer1_from_msg_id == 1
    assert len(projection.layer1_messages)==96 and not projection.layer2_messages
    assert projection.summary_batch is None
    demo=project_layers(snapshot,calculate_budget(Settings(_env_file=None,context_window_tokens=18000),static_prefix_tokens=0),
        current=(HumanMessage(content='下一问',id='message:241'),),estimator=estimator)
    assert demo.layer1_from_msg_id>1 and demo.summary_batch is not None
