"""Independently verify a captured chapter-nine demonstration."""
import argparse
from dataclasses import asdict
from datetime import datetime
from hashlib import sha256
import json
from math import isfinite, ulp
from pathlib import Path
import re

from retailq.observability.tracing import TraceRuntime
from retailq.observability.usage import GenerationUsage, TraceIntent, summarize_intent_usage


def require(condition, message):
    if not condition:
        raise ValueError(message)


def verify_trace(rows, turn_id, phases):
    trace_id = TraceRuntime.trace_id(turn_id)
    by_id = {row['id']: row for row in rows}
    require(len(rows) == len(by_id) and all(row['traceId'] == trace_id for row in rows), 'trace IDs differ')
    roots = [row for row in rows if row.get('isRootObservation')]
    require(len(roots) == len(phases) and {row['metadata'].get('phase') for row in roots} == phases and all(
        row['name'] == 'retailq.request' and row['metadata'].get('turnId') == turn_id and row['metadata'].get('intent')
        for row in roots
    ), 'request phases or intent metadata are missing')
    root_ids = {row['id'] for row in roots}
    for row in rows:
        require(row['startTime'] and row['endTime'] and datetime.fromisoformat(row['startTime']) <=
                datetime.fromisoformat(row['endTime']), 'trace duration is missing')
        cursor = row['id']
        visited = set()
        while cursor not in root_ids:
            require(cursor in by_id and cursor not in visited, 'disconnected or cyclic trace tree')
            visited.add(cursor)
            cursor = by_id[cursor].get('parentObservationId')
    require(sum(row['name'] == 'LangGraph' for row in rows) == len(phases), 'compiled graph trace is missing')


def verify_chat(receipt):
    gap, feedback = receipt['gap'], receipt['feedback']
    for entry, source in ((gap, 'retrieval_low_conf'), (feedback, 'user_feedback')):
        pool = entry['pool']
        require(pool['source'] == source and pool['raw_question'] == entry['question'], 'wrong source turn or pool entry')
        require(pool['matched_review_id'] is not None and isinstance(pool['retrieved_chunks'], list)
                and 1 <= len(pool['retrieved_chunks']) <= 3 and all(
                    chunk['text'] and type(chunk['score']) in (int, float) and isfinite(chunk['score'])
                    for chunk in pool['retrieved_chunks']),
                'the demo requires a matched review and the original retrieval snapshot')
    require(gap['turn_id'] == feedback['turn_id'] and gap['pool']['id'] != feedback['pool']['id']
            and gap['pool']['matched_review_id'] == feedback['pool']['matched_review_id']
            and gap['pool']['retrieved_chunks'] == feedback['pool']['retrieved_chunks'], 'feedback is not the original turn')
    review, repeat = receipt['review'], receipt['repeat']
    require(str(gap['pool']['matched_review_id']) == review['id'], 'approved the wrong review entry')
    index = receipt['active_index']
    require(review['review_status'] == '通过' and review['publication_state'] == 'published'
            and index['chunk_id'] == review['chunk_id'] and index['collection']
            and index['sql_fingerprint'] == index['corpus_fingerprint'] == index['vector_fingerprint']
            and re.fullmatch(r'[a-f0-9]{64}', index['sql_fingerprint']), 'approval publication is unconfirmed')
    by_pool_id = {row['id']: row for row in review['sources']}
    for entry in (gap, feedback):
        pool = entry['pool']
        source = by_pool_id.get(pool['id'], {})
        require(all(source.get(field) == pool[field] for field in ('source', 'raw_question', 'retrieved_chunks')),
                'review detail differs from the pool')
    fact = receipt['expected_fact']
    require(bool(fact) and fact in (review['approved_answer'] or '') and fact in repeat['answer']
            and review['chunk_id'] in repeat['chunk_ids'], 'repeat answer did not cite the published fact')
    query_trace = receipt['traces']['query']
    traces, turn_ids = receipt['traces'], receipt['trace_turn_ids']
    require(set(traces) == set(turn_ids) == {'query', 'tool', 'resume', 'smalltalk', 'repeat'}
            and len(set(turn_ids.values())) == len(turn_ids) and turn_ids['query'] == gap['turn_id']
            and turn_ids['repeat'] == repeat['turn_id'], 'wrong request IDs in trace evidence')
    for name, rows in traces.items():
        verify_trace(rows, turn_ids[name], {'chat', 'resume'} if name == 'resume' else {'chat'})
    require(any(row['name'] == 'knowledge-retrieval' and row['type'] == 'RETRIEVER' and row['output']
                for row in query_trace) and any(
        row['type'] == 'GENERATION' and row['input'] and (row.get('usageDetails') or {}).get('total', 0) > 0
        for row in query_trace
    ), 'Langfuse query trace or real usage is missing')
    require(any(row['type'] == 'TOOL' and row['input'] and row['output'] for row in traces['tool']),
            'Langfuse tool evidence missing')
    usage = receipt['usage_evidence']
    calculated = summarize_intent_usage((TraceIntent(**trace) for trace in usage['traces']),
                                        (GenerationUsage(**item) for item in usage['generations']))
    require([asdict(row) for row in calculated] == receipt['usage'], 'intent totals differ from the Langfuse observations')
    require(len({row['intent'] for row in receipt['usage'] if row['total_tokens'] > 0}) >= 2,
            'at least two measured intents are required')


def verify(receipt):
    verify_chat(receipt)
    runs = receipt['eval_runs']
    require(len(runs) >= 2 and len({row['id'] for row in runs}) == len(runs)
            and {'定时', '手动'} <= {row['triggered_by'] for row in runs}, 'distinct manual and scheduled eval receipts are required')
    require(len({row['metrics']['report_sha256'] for row in runs}) == len(runs), 'evaluation report was reused')
    for row in runs:
        metrics = row['metrics']
        require(row['dataset_size'] == 80 and all(type(value) in (int, float) and 0 <= value <= 1
                for value in (metrics['mrr'], metrics['faithfulness'], metrics['recall']['10']))
                and re.fullmatch(r'[a-f0-9]{64}', metrics['report_sha256']), 'a complete evaluation report is required')
    return True


def verify_reports(runs, directory: Path):
    reports = {}
    for path in directory.glob('eval-*-report.json'):
        raw = path.read_bytes()
        reports[sha256(raw).hexdigest()] = json.loads(raw)
    for row in runs:
        metrics = row['metrics']
        report = reports.get(metrics['report_sha256'])
        require(report is not None and report['complete'] and report['identity'] == metrics['identity'],
                'archived evaluation report identity or digest mismatch')
        summary = report['overall'][report['identity']['comparability']['strategy']]
        actual, archived = metrics['recall'], summary['recall']
        require(report['expected'] == row['dataset_size'] == summary['completed']
                and actual.keys() == archived.keys() and all(_same_score(actual[k], archived[k]) for k in actual)
                and _same_score(summary['mrr'], metrics['mrr'])
                and _same_score(summary['faithfulness_macro'], metrics['faithfulness'])
                and summary['answered'] == metrics['answered'] and summary['refused'] == metrics['refused']
                and metrics['denominators'] == {'retrieval': summary['answerable_completed'],
                                                 'faithfulness': summary['judge_answered']},
                'persisted evaluation metrics differ from the archived report')


def _same_score(first, second):
    # MySQL binary JSON can round a double by one representable value.
    return first == second or (type(first) in (int, float) and type(second) in (int, float)
                               and isfinite(first) and isfinite(second)
                               and abs(first - second) <= max(ulp(first), ulp(second)))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    args = parser.parse_args(argv)
    receipt = json.loads((args.directory / 'receipt.json').read_bytes())
    verify(receipt)
    verify_reports(receipt['eval_runs'], args.directory)
    print('All six chapter-nine acceptance conditions verified.')


if __name__ == '__main__':
    main()
