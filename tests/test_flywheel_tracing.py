import asyncio
import json
from typing import TypedDict
from uuid import uuid4

import pytest

from retailq.config import Settings


pytestmark = pytest.mark.anyio


class State(TypedDict, total=False):
    value: str


def _trace_settings():
    suffix = uuid4().hex
    return Settings(_env_file=None, langfuse_base_url='http://127.0.0.1:3009',
                    langfuse_public_key=f'pk-lf-{suffix}', langfuse_secret_key=f'sk-lf-{suffix}')


async def test_graph_one_trace_across_pause_resume_and_parallel_turns():
    from langgraph.checkpoint.memory import InMemorySaver
    from langgraph.graph import END, START, StateGraph
    from langgraph.types import Command, interrupt
    from langchain_core.messages import HumanMessage
    from langchain_openai import ChatOpenAI
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    from retailq.observability.tracing import TraceRuntime, observe_step, set_turn_intent
    from tests.support.servers import run_server
    from tests.support.workflow_upstream import WorkflowUpstream

    exporter = InMemorySpanExporter()
    tracing = TraceRuntime.from_settings(_trace_settings(), span_exporter=exporter)
    peer = WorkflowUpstream('zero')
    with run_server(peer.app) as url:
        model = ChatOpenAI(model='test', base_url=url, api_key='placeholder')

        async def lookup(state):
            set_turn_intent('商品咨询', 0.92)
            with observe_step('knowledge-retrieval', kind='retriever', input={'query': state['value']}) as record:
                record(output=[{'text': '真实演示片段', 'score': 0.82}])
            await model.ainvoke([HumanMessage(content=state['value'])])
            return {}

        async def pause(state):
            interrupt('continue')
            with observe_step('test-tool', kind='tool', input={'id': 123}) as record:
                record(output={'ok': True})
            return {}

        builder = StateGraph(State)
        builder.add_node('lookup', lookup)
        builder.add_node('wait', pause)
        builder.add_edge(START, 'lookup')
        builder.add_edge('lookup', 'wait')
        builder.add_edge('wait', END)
        graph = builder.compile(checkpointer=InMemorySaver()).with_config({'callbacks': tracing.callbacks})
        first, second = uuid4().hex, uuid4().hex

        async def run_turn(tid, conversation_id, question):
            config = {'configurable': {'thread_id': tid}}
            with tracing.turn(tid, conversation_id=conversation_id, phase='chat'):
                await graph.ainvoke({'value': question}, config)
            with tracing.turn(tid, conversation_id=conversation_id, phase='resume'):
                await graph.ainvoke(Command(resume='ok'), config)

        await asyncio.gather(run_turn(first, 1, '问题一'), run_turn(second, 2, '问题二'))

    await tracing.aclose()
    spans = list(exporter.get_finished_spans())
    linked = {int(tracing.trace_id(tid), 16): [] for tid in (first, second)}
    for span in spans:
        linked[span.context.trace_id].append(span)
    for collection in linked.values():
        assert [span.name for span in collection].count('retailq.request') == 2
        assert [span.name for span in collection].count('knowledge-retrieval') == 1
        assert [span.name for span in collection].count('test-tool') == 1
        assert [span.name for span in collection].count('ChatOpenAI') == 1
        found = {span.context.span_id for span in collection}
        assert all(span.parent and span.parent.span_id in found for span in collection if span.name != 'retailq.request')
        assert '商品咨询' in json.dumps([dict(span.attributes) for span in collection], ensure_ascii=False)
        assert len(peer.requests) == 2


async def test_provider_http_records_actual_embedding_and_rerank_usage():
    import httpx
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    from retailq.observability.provider_http import ObservedProviderHTTP
    from retailq.observability.tracing import TraceRuntime

    exporter = InMemorySpanExporter()
    tracing = TraceRuntime.from_settings(_trace_settings(), span_exporter=exporter)
    embedding = {'data': [{'index': 0, 'embedding': [1]}], 'usage': {'prompt_tokens': 12, 'total_tokens': 12}}
    rerank = {'results': [{'index': 0, 'relevance_score': 0.8}], 'meta': {'tokens': {'input_tokens': 40, 'output_tokens': 0}}}
    responses = iter((embedding, rerank))
    with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(200, json=next(responses)))) as client:
        with tracing.turn(uuid4().hex, conversation_id=123, phase='chat'):
            for operation, payload in (('embedding', embedding), ('rerank', rerank)):
                instrumented = ObservedProviderHTTP(client, operation)
                response = instrumented.post('http://local.test', json={'model': 'test-model', 'input': '演示'})
                assert response.json() == payload
    await tracing.aclose()
    spans = {span.name: dict(span.attributes) for span in exporter.get_finished_spans()}
    measured = [json.loads(spans[f'siliconflow-{operation}']['langfuse.observation.usage_details'])
                for operation in ('embedding', 'rerank')]
    assert measured == [{'input': 12, 'total': 12}, {'input': 40, 'output': 0}]


async def test_redacts_trace_data_and_does_not_interrupt_chat_on_export_failure():
    from opentelemetry.sdk.trace.export import SpanExporter

    from retailq.observability.masking import mask_trace
    from retailq.observability.tracing import TraceRuntime, observe_step

    filtered = mask_trace(data={'authorization': 'Bearer abcdef12345', 'address': '西湖区1号',
                                'user_question': '我的手机号是13800138000，怎么买？'})
    assert 'abcdef12345' not in json.dumps(filtered) and '13800138000' not in json.dumps(filtered)
    assert '西湖区1号' not in json.dumps(filtered, ensure_ascii=False)
    assert '怎么买' in filtered['user_question']
    for value in ('我的收件地址是青禾市示例路88号3栋501室，接下来怎么处理？',
                  '我的地址在青禾市示例路88号3栋501室。',
                  '{"address":"青禾市示例路88号3栋501室"}'):
        assert '青禾市示例路88号' not in mask_trace(data=value)
    assert mask_trace(data='怎样修改收件地址？') == '怎样修改收件地址？'
    turn_id = 'eaf93c30b2b13800138000d059a69ebb'
    assert mask_trace(data={'turnId': turn_id})['turnId'] == turn_id
    assert '示例路88号' not in mask_trace(data='收件地址是青禾市，示例路88号3栋501室。怎么更改？')
    assert '示例路88号' not in mask_trace(data='请寄到青禾市示例路88号。')
    assert 'customer@example.com' not in mask_trace(data='我的邮箱是 customer@example.com')
    nested = '{"address":{"city":"Demo Town","street":"Example Road 88","unit":"501"},"status":"ok"}'
    assert json.loads(mask_trace(data=nested)) == {'address': '[已遮盖]', 'status': 'ok'}

    class FailingExporter(SpanExporter):
        def export(self, spans):
            raise OSError('simulated telemetry outage')

    tracing = TraceRuntime.from_settings(_trace_settings(), span_exporter=FailingExporter())
    with tracing.turn(uuid4().hex, conversation_id=4, phase='chat'):
        with observe_step('probe') as record:
            record(output={'ok': True})
    await tracing.aclose()
