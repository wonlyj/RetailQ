from datetime import datetime, timezone

import httpx


def test_usage_uses_final_intent_for_preclassification_calls():
    from retailq.observability.usage import GenerationUsage, TraceIntent, summarize_intent_usage

    rows = summarize_intent_usage(
        [TraceIntent('a', '商品咨询'), TraceIntent('b', '物流')],
        [GenerationUsage('a', 'classify', 10, 2, 12), GenerationUsage('a', 'answer', 50, 15, 65),
         GenerationUsage('b', 'answer', 12, 6, 18)],
    )
    assert [(row.intent, row.requests, row.generations, row.total_tokens) for row in rows] == [
        ('商品咨询', 1, 2, 77), ('物流', 1, 1, 18),
    ]


def test_usage_handles_duplicates_partial_and_unclassified():
    from retailq.observability.usage import GenerationUsage, TraceIntent, summarize_intent_usage

    one = GenerationUsage('chat', 'phase1', 11, 4, None)
    rows = summarize_intent_usage(
        [TraceIntent('chat', None), TraceIntent('chat', '物流'), TraceIntent('unclassified', None)],
        [one, one, GenerationUsage('chat', 'resume', None, 2, None),
         GenerationUsage('background', 'evaluation', 100, 10, 110)],
    )
    assert [(row.intent, row.requests, row.generations, row.input_tokens, row.output_tokens, row.total_tokens,
             row.missing_usage) for row in rows] == [('物流', 1, 2, 11, 6, 15, 1), ('未识别', 1, 0, 0, 0, 0, 0)]


def test_observation_reader_uses_cursor_and_reads_complete_selected_traces():
    from retailq.observability.usage import LangfuseUsageReader

    requests = []

    def transport(request):
        params = request.url.params
        requests.append(params)
        if params.get('traceId') is None:
            if params.get('cursor') is None:
                return httpx.Response(200, json={
                    'data': [{'traceId': 'resume-only', 'metadata': {'traceKind': 'chat', 'phase': 'resume'}}],
                    'meta': {'cursor': '2'},
                })
            return httpx.Response(200, json={
                'data': [{'traceId': 'selected', 'metadata': {'traceKind': 'chat', 'phase': 'chat', 'intent': '物流'}}],
                'meta': {'cursor': None},
            })
        return httpx.Response(200, json={
            'data': [{'id': 'generation-1', 'type': 'GENERATION', 'usageDetails': {
                        'input': 9, 'input_cache_read': 8, 'output': 3, 'output_reasoning': 2,
                        'input_priority': 17, 'total': 22}},
                     {'id': 'span', 'type': 'SPAN'}],
            'meta': {'cursor': None},
        })

    now = datetime(2026, 12, 1, 1, tzinfo=timezone.utc)
    later = now.replace(hour=2)
    with httpx.Client(base_url='http://127.0.0.1:3009', transport=httpx.MockTransport(transport)) as client:
        rows = LangfuseUsageReader(client).summarize(since=now, until=later)
    assert [(row.intent, row.input_tokens, row.output_tokens, row.total_tokens) for row in rows] == [('物流', 17, 5, 22)]
    assert requests[1]['cursor'] == '2'
    assert requests[-1]['traceId'] == 'selected' and 'fromStartTime' not in requests[-1]
