import pytest


@pytest.mark.parametrize('text',[
    '别帮我建工单','不要创建工单','怎么创建工单？','工单是什么意思？','客服说“帮我建个工单”这是什么意思',
    '我要投诉你们的平台','订单1001的物流在哪里',
])
def test_no_explicit_ticket_request_is_not_authorization(text):
    from retailq.workflow.ticket_requests import resolve_ticket_request
    assert resolve_ticket_request(({'id':1,'content':text},)) is None


def test_explicit_request_waits_for_real_description_then_merges_only_user_facts():
    from retailq.workflow.ticket_requests import resolve_ticket_request
    first={'id':1,'content':'帮我建个工单'}
    pending=resolve_ticket_request((first,))
    assert pending.request_message_id==1 and pending.description==''
    filled=resolve_ticket_request((first,{'id':2,'content':'订单1001的杯子收到时已经破损，请售后处理'}))
    assert filled.description=='订单1001的杯子收到时已经破损，请售后处理'
    assert filled.description_message_ids==(2,)
    assert resolve_ticket_request((first,{'id':3,'content':'先别建工单了'})) is None
