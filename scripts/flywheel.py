"""Run the knowledge-gap worker or validate its prompts against demo samples."""
import argparse
import asyncio
from dataclasses import asdict
from hashlib import sha256
import json
import logging
from pathlib import Path

from retailq.config import Settings
from retailq.db import Database
from retailq.errors import ServiceError
from retailq.flywheel.evaluation import FlywheelEvaluator
from retailq.flywheel.model import FlywheelModel, PendingGap
from retailq.flywheel.queue import FlywheelQueue
from retailq.flywheel.worker import run_evaluation_worker, run_worker
from retailq.knowledge.corpus import _write
from retailq.knowledge.qa_gateway import prompt
from retailq.observability.tracing import TraceRuntime


async def validate_prompts(model, cases_path: Path, output: Path):
    raw = cases_path.read_bytes()
    cases = [json.loads(line) for line in raw.decode('utf-8').splitlines() if line.strip()]
    if not cases or len({case['id'] for case in cases}) != len(cases):
        raise ValueError('prompt validation requires unique annotated samples')
    output.mkdir(parents=True, exist_ok=False)
    report = {
        'case_file_hash': sha256(raw).hexdigest(),
        'model': model.settings.openai_model,
        'prompts': {name: sha256(prompt(name).encode()).hexdigest()
                    for name in ('flywheel_normalize.txt', 'flywheel_dedup.txt')},
        'rows': [],
    }
    path = output / 'results.json'
    for case in cases:
        row = {'id': case['id'], 'kind': case['kind'], 'passed': False}
        try:
            if case['kind'] == 'normalize':
                gap = await model.normalize(case['question'], case['retrieved_chunks'])
                row['output'] = gap.model_dump()
                row['passed'] = (all(term in gap.question for term in case['required_terms'])
                                 and all(term in gap.suggested_answer for term in case['answer_terms']))
            elif case['kind'] == 'match':
                row['output'] = await model.match(case['question'], tuple(PendingGap(**entry) for entry in case['pending']))
                row['expected'] = case['expected']
                row['passed'] = row['output'] == row['expected']
            else:
                raise ValueError('unknown validation sample kind')
        except ServiceError as exc:
            row['error'] = exc.code
        report['rows'].append(row)
        _write(path, report)
    return report


async def _run(args):
    settings = Settings()
    if not settings.is_ready:
        raise SystemExit('Configure the model endpoint before running the flywheel.')
    tracing = TraceRuntime.from_settings(settings)
    try:
        with FlywheelModel(settings, trace_runtime=tracing) as model:
            if args.command == 'validate-prompts':
                report = await validate_prompts(model, args.cases, args.output)
                passed = sum(row['passed'] for row in report['rows'])
                print(f'{passed}/{len(report["rows"])} prompt samples passed.')
                return int(passed != len(report['rows']))
            database = Database(settings)
            try:
                evaluation = FlywheelEvaluator(database, settings, tracing=tracing)
                if args.command == 'evaluate':
                    key = args.run_key or sha256(str(args.output.resolve()).encode()).hexdigest()
                    saved = await evaluation.run_evaluation(triggered_by='手动', run_key=key, output=args.output)
                    print(json.dumps({'run_id': str(saved.id), **saved.metrics}, ensure_ascii=False))
                    return 0
                queue = FlywheelQueue(database, model)
                if args.command == 'process':
                    result = await queue.process_batch(limit=args.limit, after_id=args.after_id)
                    print(json.dumps(asdict(result), ensure_ascii=False))
                    return int(result.failed > 0)
                if args.once:
                    await queue.process_batch(limit=args.limit)
                    if settings.flywheel_eval_enabled:
                        await evaluation.run_due(Path(settings.flywheel_eval_output))
                    return 0
                async with asyncio.TaskGroup() as workers:
                    workers.create_task(run_worker(queue, poll_seconds=args.poll_seconds, batch_size=args.limit))
                    if settings.flywheel_eval_enabled:
                        workers.create_task(run_evaluation_worker(evaluation, Path(settings.flywheel_eval_output)))
            finally:
                database.close()
    finally:
        await tracing.aclose()
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    process = sub.add_parser('process')
    process.add_argument('--limit', type=int, choices=range(1, 101), default=20, metavar='1..100')
    process.add_argument('--after-id', type=int, help='start a one-off batch after this problem-pool ID')
    worker = sub.add_parser('worker')
    worker.add_argument('--limit', type=int, choices=range(1, 101), default=20, metavar='1..100')
    worker.add_argument('--poll-seconds', type=float, default=2.0)
    worker.add_argument('--once', action='store_true', help='run one due cycle and exit')
    evaluate = sub.add_parser('evaluate')
    evaluate.add_argument('--output', type=Path, required=True)
    evaluate.add_argument('--run-key')
    validate = sub.add_parser('validate-prompts')
    validate.add_argument('--cases', type=Path, required=True)
    validate.add_argument('--output', type=Path, required=True)
    args = parser.parse_args(argv)
    if args.command == 'worker' and args.poll_seconds <= 0:
        parser.error('--poll-seconds must be positive')
    logging.basicConfig(level=logging.INFO, format='%(levelname)s %(message)s')
    return asyncio.run(_run(args))


if __name__ == '__main__':
    raise SystemExit(main())
