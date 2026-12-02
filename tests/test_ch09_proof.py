from copy import deepcopy
from dataclasses import asdict

import pytest


def example():
    from retailq.observability.tracing import TraceRuntime
    from retailq.observability.usage import GenerationUsage, TraceIntent, summarize_intent_usage

    turn_ids = {name: f'{i:032x}' for i, name in enumerate(('query', 'tool', 'resume', 'smalltalk', 'repeat'), 1)}
    question = '演示耗材多久更换？'
    pool = {'source': 'retrieval_low_conf', 'raw_question': question,
            'retrieved_chunks': [{'text': '实际召回', 'score': 0.18}], 'matched_review_id': 2, 'id': '20'}
    feedback = {**deepcopy(pool), 'source': 'user_feedback', 'id': '21'}
    intents = [TraceIntent(TraceRuntime.trace_id(turn_ids['query']), '商品咨询'),
               TraceIntent(TraceRuntime.trace_id(turn_ids['tool']), '物流')]
    generations = [GenerationUsage(intents[0].trace_id, 'model', 60, 17, 77),
                   GenerationUsage(intents[1].trace_id, 'model', 8, 2, 10)]

    def observations(name):
        turn_id = turn_ids[name]
        time = '2026-12-01T00:00:00Z'
        trace = {'traceId': TraceRuntime.trace_id(turn_id), 'startTime': time, 'endTime': time,
                 'input': '模型输入', 'output': '观察项结果'}
        rows = []
        phases = ('chat', 'resume') if name == 'resume' else ('chat',)
        for phase in phases:
            rows.extend([
                {**trace, 'id': f'{phase}-root', 'name': 'retailq.request', 'type': 'SPAN', 'isRootObservation': True,
                 'metadata': {'phase': phase, 'intent': '商品咨询', 'turnId': turn_id}},
                {**trace, 'id': f'{phase}-graph', 'name': 'LangGraph', 'type': 'CHAIN',
                 'parentObservationId': f'{phase}-root'},
            ])
        if name == 'query':
            rows.extend([
                {**trace, 'id': 'retriever', 'parentObservationId': 'chat-graph',
                 'name': 'knowledge-retrieval', 'type': 'RETRIEVER'},
                {**trace, 'id': 'model', 'parentObservationId': 'chat-graph', 'name': 'ChatOpenAI',
                 'type': 'GENERATION', 'usageDetails': {'total': 77}},
            ])
        if name == 'tool':
            rows.append({**trace, 'id': 'tool', 'parentObservationId': 'chat-graph', 'name': 'tool-execution', 'type': 'TOOL'})
        return rows

    return {
        'gap': {'question': question, 'turn_id': turn_ids['query'], 'pool': pool},
        'feedback': {'question': question, 'turn_id': turn_ids['query'], 'pool': feedback},
        'review': {'id': '2', 'review_status': '通过', 'publication_state': 'published',
                   'chunk_id': '17', 'approved_answer': '演示规则：每37天。',
                   'sources': [deepcopy(pool), deepcopy(feedback)]},
        'repeat': {'answer': '演示规则为每37天。[1]', 'chunk_ids': ['17'], 'turn_id': turn_ids['repeat']},
        'active_index': {'chunk_id': '17', 'collection': 'test_corpus', 'sql_fingerprint': 'a' * 64,
                         'corpus_fingerprint': 'a' * 64, 'vector_fingerprint': 'a' * 64}, 'expected_fact': '37',
        'traces': {name: observations(name) for name in turn_ids}, 'trace_turn_ids': turn_ids,
        'usage': [asdict(row) for row in summarize_intent_usage(intents, generations)],
        'usage_evidence': {'traces': [asdict(row) for row in intents], 'generations': [asdict(row) for row in generations]},
        'eval_runs': [{'id': '1', 'dataset_size': 80, 'triggered_by': '手动', 'metrics': {
            'mrr': 0.7, 'recall': {'10': 0.9}, 'faithfulness': 0.9, 'report_sha256': 'a' * 64,
        }}, {'id': '2', 'dataset_size': 80, 'triggered_by': '定时', 'metrics': {
            'mrr': 0.8, 'recall': {'10': 0.9}, 'faithfulness': 0.9, 'report_sha256': 'b' * 64,
        }}],
    }


def test_ch09_proof_rejects_mismatched_turn_and_eval_receipts():
    from scripts.ch09_proof import verify

    payload = example()
    assert verify(payload)
    cases = [
        ('feedback', 'pool', 'raw_question', '新一轮误绑原话'),
        ('feedback', 'pool', 'retrieved_chunks', [{'text': '错轮证据', 'score': 0.18}]),
        ('active_index', 'vector_fingerprint', 'b' * 64),
        ('eval_runs', 1, 'id', '1'),
        ('eval_runs', 1, 'metrics', 'report_sha256', 'a' * 64),
        ('traces', 'query', 3, 'usageDetails', {}),
        ('traces', 'query', 3, 'parentObservationId', 'orphan'),
        ('traces', 'resume', 2, 'isRootObservation', False),
        ('review', 'chunk_id', '99'),
        ('usage', 0, 'output_tokens', 500),
    ]
    for *path, wrong in cases:
        changed = deepcopy(payload)
        target = changed
        for key in path[:-1]:
            target = target[key]
        target[path[-1]] = wrong
        with pytest.raises(ValueError):
            verify(changed)


def test_metrics_must_match_the_original_report(tmp_path):
    from hashlib import sha256
    import json
    import math

    from scripts.ch09_proof import verify_reports

    strategy = 'hybrid_rerank'
    identity = {'comparability': {'strategy': strategy}}
    metrics = {'mrr': .9, 'recall': {'10': .98}, 'faithfulness': .8, 'identity': identity,
               'answered': 40, 'refused': 40, 'denominators': {'retrieval': 64, 'faithfulness': 40}}
    report = {'complete': True, 'identity': identity, 'expected': 80, 'overall': {strategy: {
        'completed': 80, 'mrr': .9, 'recall': {'10': .98}, 'faithfulness_macro': .8,
        'answered': 40, 'refused': 40, 'answerable_completed': 64, 'judge_answered': 40,
    }}}
    path = tmp_path / 'eval-manual-report.json'
    path.write_text(json.dumps(report), encoding='utf-8')
    row = {'dataset_size': 80, 'metrics': {**metrics, 'report_sha256': sha256(path.read_bytes()).hexdigest()}}
    verify_reports([row], tmp_path)
    row['metrics']['faithfulness'] = math.nextafter(.8, 1.0)
    verify_reports([row], tmp_path)
    row['metrics']['faithfulness'] = .95
    with pytest.raises(ValueError):
        verify_reports([row], tmp_path)
