import pytest
from langchain_core.messages import AIMessage,HumanMessage

from retailq.errors import ServiceError


@pytest.mark.parametrize('value',['{"summary":1}','{"summary":"a","x":1}',
    '{"summary":"a","summary":"b"}','```json\n{"summary":"x"}\n```','not json',
    '{"summary":"'+'字'*201+'"}'])
def test_summary_output_rejects_invalid_or_unbounded_content(value):
    from retailq.conversation_context.summarization import parse_summary_output
    with pytest.raises(ServiceError):parse_summary_output(value)


def test_summary_output_preserves_identifiers_and_allows_empty_facts():
    from retailq.conversation_context.summarization import parse_summary_output
    assert parse_summary_output('{"summary":"订单00123，手机号18000000000，尚待核查。"}')=='订单00123，手机号18000000000，尚待核查。'
    assert parse_summary_output('{"summary":""}')==''


def test_summary_background_is_separate_from_new_original_batch():
    from retailq.conversation_context.contracts import SummaryBatch,SummarySegment
    from retailq.conversation_context.summarization import build_summary_messages
    import json
    batch=SummaryBatch('synthetic',1,'owner',2,3,4,5,(HumanMessage('后来只想查询物流'),AIMessage('还在核查')),
        (SummarySegment(1,1,2,'原订单00123，已知早期诉求。',100,30),),100)
    messages=build_summary_messages(batch)
    assert [m.type for m in messages]==['system','human']
    data=json.loads(messages[1].content)
    assert data['background']==['原订单00123，已知早期诉求。']
    assert [row['content'] for row in data['batch']]==['后来只想查询物流','还在核查']


def test_protocol_success_is_not_semantic_evaluation_success():
    from scripts.evaluate_context_summary import summarize_report
    report={'rows':[{'id':'synthetic','protocol_valid':True,'identifier_checks':{'00123':True},'author_review':None}]}
    assert summarize_report(report)['status']=='pending'
    report['rows'][0]['author_review']={'pass':False,'note':'新增未出现事实'}
    assert summarize_report(report)['status']=='fail'
    report['rows'][0]['author_review']={'pass':True,'note':'逐字核对号码及事实'}
    assert summarize_report(report)['status']=='pass'
    report['rows'][0]['identifier_checks']['00123']=False
    assert summarize_report(report)['status']=='fail'


@pytest.mark.anyio
async def test_summary_disables_thinking_only_for_its_official_deepseek_control():
    from retailq.gateway import OpenAIModelGateway
    from tests.test_gateway import settings_for
    from tests.support.servers import run_server
    from tests.support.upstream import ControlledUpstream
    from langchain_core.messages import SystemMessage
    peer=ControlledUpstream(text='{"summary":"订单00123尚待核查。"}')
    with run_server(peer.app) as url:
        gateway=OpenAIModelGateway(settings_for(url))
        gateway.settings=gateway.settings.model_copy(update={'openai_base_url':'https://api.deepseek.com/v1','openai_model':'deepseek-flash'})
        try:
            result=await gateway.summarize_context([SystemMessage('[context_summary]'),HumanMessage('合成订单00123待核查')],max_tokens=864)
            assert result.content=='订单00123尚待核查。'
            assert peer.requests[-1][0]['thinking']=={'type':'disabled'}
            await gateway.resolve_query([SystemMessage('[workflow_resolve]'),HumanMessage('合成订单00123')],max_tokens=256)
            assert 'thinking' not in peer.requests[-1][0]
        finally:await gateway.aclose()
