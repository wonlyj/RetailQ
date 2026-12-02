"""Capture the chapter-nine flywheel on the local acceptance database."""
import argparse
from dataclasses import asdict
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
from shutil import copyfile
from time import sleep
from urllib.parse import urlsplit
from uuid import uuid4

import httpx

from retailq.config import Settings
from retailq.db import Database
from retailq.knowledge.corpus import CorpusStore
from retailq.knowledge.milvus_store import MilvusKnowledgeStore
from retailq.knowledge.models import KnowledgeChunk
from retailq.knowledge.rag_models import LowConfidenceQuestion
from retailq.knowledge.repository import record
from retailq.knowledge.text import content_fingerprint
from retailq.observability.tracing import TraceDestination, TraceRuntime
from retailq.observability.usage import LangfuseUsageReader, summarize_intent_usage
from retailq.workflow.models import WorkflowTurn
from scripts.ch08_proof import read_events
from scripts.ch09_proof import require, verify, verify_chat, verify_reports
from scripts.migrate_workflow import validate_scope


ORIGIN = 'http://127.0.0.1:18809'


def write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def read_pool(database, turn_id, pool_attribute):
    with database.sessions() as session:
        turn = session.get(WorkflowTurn, turn_id)
        pool_id = turn.payload.get(pool_attribute)
        require(pool_id is not None, f'missing pool receipt: {pool_attribute}')
        pool = session.get(LowConfidenceQuestion, pool_id)
        require(pool.conversation_id == turn.conversation_id, 'pool entry has different conversation')
        require(pool.retrieved_chunks == turn.payload.get('retrieved_chunks'), 'pool differs from original turn evidence')
        return {
            'id': str(pool.id), 'source': pool.source, 'raw_question': pool.raw_question,
            'retrieved_chunks': pool.retrieved_chunks, 'matched_review_id': pool.matched_review_id,
        }


def request(client, method, path, **kwargs):
    response = client.request(method, path, **kwargs)
    response.raise_for_status()
    return response


def console(client, review_id):
    return request(client, 'GET', f'/api/flywheel/reviews/{review_id}').json()


def capture_turn(client, output, name, user, question, **extra):
    path = output / f'{name}.sse'
    response = request(client, 'POST', '/api/chat/stream', json={'user_id': user, 'message': question, **extra})
    path.write_text(response.text, encoding='utf-8')
    events = read_events(path)
    frames = dict(events)
    require('done' in frames and 'error' not in frames, f'{name} did not complete; see {path}')
    return {
        **frames['meta'], 'question': question, 'message_id': frames['actions']['message_id'],
        'answer': ''.join(data['text'] for kind, data in events if kind == 'token'),
        'chunk_ids': [citation['chunk_id'] for citation in frames.get('sources', {}).get('citations', [])],
    }


def trace_rows(reader, turn_id):
    return list(reader.observations(traceId=TraceRuntime.trace_id(turn_id), fields='basic,metadata,usage,io,time,model'))


def capture_resume(client, output):
    user = 'ch09-resume-' + uuid4().hex[:16]
    response = request(client, 'POST', '/api/chat/stream', json={'user_id': user, 'message': '这个能退吗'})
    pause = output / 'pause.sse'
    pause.write_text(response.text, encoding='utf-8')
    frames = dict(read_events(pause))
    require('paused' in frames and 'order_selector' in frames, 'the demo must stop at order selection')
    card = frames['order_selector']
    path = '/api/conversations/{conversation_id}/turns/{turn_id}/resume'.format(**card)
    resumed = request(client, 'POST', path, json={'user_id': user, 'interrupt_id': card['interrupt_id'],
                                                'request_key': uuid4().hex, 'cancel': True})
    resume = output / 'resume.sse'
    resume.write_text(resumed.text, encoding='utf-8')
    events = dict(read_events(resume))
    require(events['cancelled']['turn_id'] == card['turn_id'], 'resume did not complete the paused turn')
    return card['turn_id']


def read_published_index(settings, database, review):
    chunk_id = int(review['chunk_id'])
    snapshot = CorpusStore(Path(settings.knowledge_data_dir), None).active()
    require(chunk_id in snapshot.approved_ids, 'review is missing from active index manifest')
    with database.sessions() as session:
        chunk = session.get(KnowledgeChunk, chunk_id)
        require(chunk.vectorize_status == 'done' and chunk.vector_id == str(chunk_id), 'SQL publication missing')
        sql_fingerprint = content_fingerprint(record(chunk).draft)
    vectors = MilvusKnowledgeStore(settings.milvus_uri, {}, collection=snapshot.collection)
    try:
        vector_fingerprint = vectors.fingerprints([chunk_id]).get(chunk_id)
    finally:
        vectors.close()
    return {'chunk_id': str(chunk_id), 'collection': snapshot.collection, 'sql_fingerprint': sql_fingerprint,
            'corpus_fingerprint': dict(snapshot.fingerprints)[chunk_id], 'vector_fingerprint': vector_fingerprint}


def capture(args, client):
    settings = Settings()
    validate_scope(settings, 'acceptance')
    expected_identity = sha256(json.dumps(['127.0.0.1', 3308, 'retailq_test']).encode()).hexdigest()
    identity = request(client, 'GET', '/api/workflow/identity').json()
    require(identity.get('database_identity') == expected_identity, 'server does not use the 3308 acceptance database')
    destination = TraceDestination.from_settings(Settings(_env_file=args.trace_env)) if args.trace_env else TraceDestination.from_settings(settings)
    require(destination is not None, 'configure the local Langfuse project keys')
    require(urlsplit(destination.base_url).hostname in ('127.0.0.1', 'localhost', '::1'), 'acceptance requires loopback Langfuse')
    output = args.output
    database = Database(settings)
    try:
        with httpx.Client(base_url=destination.base_url, auth=(destination.public_key, destination.secret_key),
                          timeout=20, trust_env=False) as telemetry:
            reader = LangfuseUsageReader(telemetry)
            if args.phase == 'seed':
                output.mkdir(parents=True, exist_ok=False)
                since = datetime.now(timezone.utc)
                user = 'ch09-demo-' + uuid4().hex[:16]
                gap = capture_turn(client, output, 'gap', user, args.question)
                gap['pool'] = read_pool(database, gap['turn_id'], 'low_confidence_question_id')
                require(gap['pool']['source'] == 'retrieval_low_conf', 'choose a gap blocked by retrieval')
                require('知识库没有足够可靠的依据' in gap['answer'], 'fallback reply was missing')
                # Use a later turn in the same conversation before rating the older reply.
                capture_turn(client, output, 'later', user, '你好！', conversation_id=gap['conversation_id'])
                path = '/api/conversations/{conversation_id}/messages/{message_id}/feedback'.format(**gap)
                rated = request(client, 'POST', path, json={'user_id': user, 'value': 'down'}).json()
                feedback = {'question': gap['question'], 'pool': read_pool(database, gap['turn_id'], 'user_feedback_pool_id')}
                require(rated['pool_id'] == feedback['pool']['id'], 'unexpected feedback receipt')
                require(request(client, 'POST', path, json={'user_id': user, 'value': 'down'}).json() == rated,
                        'feedback retry changed the pool receipt')
                tool = capture_turn(client, output, 'tool', 'ch09-tool-' + uuid4().hex[:16], '帮我查订单 1001 的物流到了哪里？')
                write(output / 'seed.json', {'gap': gap, 'feedback': feedback, 'tool': tool, 'since': since.isoformat()})
                print('Demo data captured. Run the gap worker, then inspect /flywheel.')
                return

            seed = json.loads((output / 'seed.json').read_bytes())
            gap, feedback, tool = seed['gap'], seed['feedback'], seed['tool']
            feedback['turn_id'] = gap['turn_id']
            gap['pool'] = read_pool(database, gap['turn_id'], 'low_confidence_question_id')
            feedback['pool'] = read_pool(database, gap['turn_id'], 'user_feedback_pool_id')
            require(gap['pool']['retrieved_chunks'] == feedback['pool']['retrieved_chunks'], 'feedback lost the original snapshots')
            review_id = gap['pool']['matched_review_id']
            require(review_id and feedback['pool']['matched_review_id'] == review_id, 'gap and feedback did not merge')
            review = console(client, review_id)
            for entry in (gap, feedback):
                pool = entry['pool']
                require(any(row['id'] == pool['id'] and row['retrieved_chunks'] == pool['retrieved_chunks']
                            for row in review['sources']), 'review detail omitted source snapshots')
            require(review['review_status'] == '通过' and review['chunk_id'] is not None, 'approve the demo review first')
            repeat = capture_turn(client, output, 'repeat', 'ch09-repeat-' + uuid4().hex[:16], gap['question'])
            resume_turn_id = capture_resume(client, output)
            later_turn_id = dict(read_events(output / 'later.sse'))['meta']['turn_id']
            trace_turn_ids = {'query': gap['turn_id'], 'tool': tool['turn_id'], 'resume': resume_turn_id,
                              'smalltalk': later_turn_id, 'repeat': repeat['turn_id']}
            receipt = {
                'gap': gap, 'feedback': feedback, 'review': review, 'repeat': repeat,
                'trace_turn_ids': trace_turn_ids,
                'active_index': read_published_index(settings, database, review),
                'expected_fact': args.fact,
            }
            for attempt in range(20):
                receipt['traces'] = {name: trace_rows(reader, key) for name, key in trace_turn_ids.items()}
                observed_traces, observed_generations = reader.read_usage(
                    since=datetime.fromisoformat(seed['since']), until=datetime.now(timezone.utc),
                )
                receipt['usage'] = [asdict(row) for row in summarize_intent_usage(observed_traces, observed_generations)]
                receipt['usage_evidence'] = {'traces': [asdict(row) for row in observed_traces],
                                             'generations': [asdict(row) for row in observed_generations]}
                try:
                    verify_chat(receipt)
                    break
                except ValueError:
                    if attempt == 19:
                        write(output / 'capture-incomplete.json', receipt)
                        raise
                    sleep(1)
            write(output / 'receipt.json', receipt)
            print('Chat evidence verified. Attach manual and scheduled evaluation reports.')
    finally:
        database.close()


def attach(args, client):
    receipt_path = args.output / 'receipt.json'
    receipt = json.loads(receipt_path.read_bytes())
    runs = request(client, 'GET', '/api/flywheel/evaluations', params={'limit': 100}).json()['runs']
    for label, path in (('manual', args.manual), ('scheduled', args.scheduled)):
        digest = sha256(path.read_bytes()).hexdigest()
        require(any(row['metrics']['report_sha256'] == digest for row in runs), f'unregistered {label} report')
        copyfile(path, args.output / f'eval-{label}-report.json')
    selected = {sha256(path.read_bytes()).hexdigest() for path in (args.manual, args.scheduled)}
    receipt['eval_runs'] = [row for row in runs if row['metrics']['report_sha256'] in selected]
    verify(receipt)
    verify_reports(receipt['eval_runs'], args.output)
    write(receipt_path, receipt)
    print('Chapter-nine acceptance receipt verified.')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    parser.add_argument('--trace-env', type=Path)
    sub = parser.add_subparsers(dest='phase', required=True)
    sub.add_parser('seed').add_argument('--question', required=True)
    sub.add_parser('capture').add_argument('--fact', required=True)
    reports = sub.add_parser('attach')
    reports.add_argument('--manual', required=True, type=Path)
    reports.add_argument('--scheduled', required=True, type=Path)
    args = parser.parse_args(argv)
    with httpx.Client(base_url=ORIGIN, timeout=150, trust_env=False) as client:
        if args.phase == 'attach':
            attach(args, client)
        else:
            capture(args, client)


if __name__ == '__main__':
    main()
