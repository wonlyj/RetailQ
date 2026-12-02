"""Fit the chapter-nine gate from frozen chapter-four hybrid-rerank results."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import time

from retailq.config import Settings
from retailq.flywheel.confidence import EvidenceConfidencePolicy, STRATEGY, confidence_runtime_identity, fit_calibration
from retailq.knowledge.answer import ConfidencePolicy
from retailq.knowledge.corpus import CorpusStore, _write
from retailq.knowledge.evaluation.contracts import read_cases
from retailq.knowledge.policy import policy_identity


ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / 'evals/ch04_cases.jsonl'


def _source(split):
    return ROOT / 'artifacts/evals/ch04' / ('calibration-v7' if split == 'calibration' else 'test-v2')


def _cases(split):
    return {case.eval_id: case for case in read_cases(CASES) if case.split == split}


def _scores(row):
    scores = {}
    for candidate in sorted(row['candidates'], key=lambda hit: hit['rank']):
        scores.setdefault(candidate['id'], float(candidate['score']))
    return list(scores.values())[:10]


def _archive_matches(archived, current):
    # Old policy identities also protected final-answer budgets; the archived
    # retrieval scores only depend on the model endpoints and retrieval code.
    keys = ('query_hash', 'corpus_hash', 'strategy', 'prompt_hash')
    return all(archived.get(key) == current[key] for key in keys) and (
        archived.get('model', '').rsplit('|', 2)[0] == current['model'].rsplit('|', 2)[0]
    )


def collect_archive(*, split: str, source: Path, output: Path, settings: Settings) -> Path:
    raw = (source / 'checkpoint.json').read_bytes()
    manifest = json.loads((source / 'manifest.json').read_bytes())
    identity = manifest['identity']
    snapshot = CorpusStore(Path(settings.knowledge_data_dir), None).active()
    known = identity['policy_identity']
    if (manifest['status'] != 'completed' or identity['split'] != split
            or identity['corpus_hash'] != snapshot.corpus_hash
            or not any(_archive_matches(known, policy_identity(settings, snapshot, STRATEGY, version=version))
                       for version in (1, 2))):
        raise ValueError('archive scope or model/retrieval identity does not match the active corpus')
    cases = _cases(split)
    rows = [row for row in json.loads(raw)['rows'] if row['strategy'] == STRATEGY]
    if len(rows) != len(cases) or {row['eval_id'] for row in rows} != set(cases):
        raise ValueError('archive does not contain the complete declared split')
    compact = []
    for row in sorted(rows, key=lambda value: value['eval_id']):
        case = cases[row['eval_id']]
        if (row['phase'] != 'complete' or row['split'] != split or row['answerable'] != case.answerable
                or row['filters'] != case.filters or row['bucket'] != case.bucket):
            raise ValueError(f'{case.eval_id}: archive attribution is inconsistent')
        recall = row['metrics']['recall']['10']
        compact.append({
            'id': case.eval_id, 'bucket': case.bucket, 'filters': case.filters, 'scores': _scores(row),
            'sufficient': bool(case.relevant_groups and recall == 1.0), 'answerable': case.answerable,
        })
    output.mkdir(parents=True, exist_ok=False)
    checkpoint = output / 'checkpoint.json'
    _write(checkpoint, {
        'version': 1, 'split': split, 'identity': confidence_runtime_identity(settings, snapshot),
        'archive_hash': sha256(raw).hexdigest(), 'archive_path': str(source.resolve()),
        'corpus_hash': snapshot.corpus_hash, 'case_file_hash': sha256(CASES.read_bytes()).hexdigest(),
        'legacy_policy_identities': [known], 'legacy_policy_hash': identity['policy_hash'], 'rows': compact,
    })
    return checkpoint


def collect_live(*, split: str, output: Path, settings: Settings) -> Path:
    from retailq.db import Database
    from retailq.knowledge.evaluation.contracts import load_cases
    from retailq.knowledge.evaluation.metrics import retrieval_metrics
    from retailq.knowledge.query import QueryNormalizer
    from retailq.knowledge.rerank import Reranker
    from retailq.knowledge.retrieval import RetrievalEngine
    from retailq.knowledge.retrieval_contracts import RetrievalFilters
    from retailq.knowledge.runtime import KnowledgeRuntime

    if output.exists():
        raise ValueError('refusing to overwrite a collection')
    settings = settings.model_copy(update={'knowledge_enabled': True})
    database = Database(settings)
    runtime = reranker = None
    try:
        runtime = KnowledgeRuntime.open(settings, database)
        snapshot = runtime.corpus.active()
        cases = load_cases(CASES, snapshot, repository=runtime.service.repository)
        synonyms = json.loads((ROOT / 'examples/knowledge/synonyms.json').read_bytes())['terms']
        normalizer = QueryNormalizer(runtime.query_gateway.normalize, synonyms)
        reranker = Reranker(settings.rerank_base_url, settings.effective_rerank_key,
                            proxy=settings.rerank_proxy.get_secret_value(), timeout_seconds=settings.rerank_timeout_seconds)
        rows = []
        with runtime.vectors.open(snapshot.collection) as vectors:
            engine = RetrievalEngine(runtime.service.repository, runtime.embedding, vectors, reranker)
            for mapped in cases:
                case = mapped.case
                if case.split != split:
                    continue
                deadline = time.monotonic() + settings.knowledge_query_timeout_seconds
                understood = normalizer.understand(case.query, deadline=deadline)
                result = engine.retrieve(understood, snapshot, STRATEGY, RetrievalFilters(**case.filters), deadline=deadline)
                recall = retrieval_metrics([chunk.id for chunk in result.candidates], mapped.groups).recall[10]
                rows.append({
                    'id': case.eval_id, 'bucket': case.bucket, 'filters': case.filters, 'answerable': case.answerable,
                    'sufficient': bool(mapped.groups and recall == 1.0),
                    'scores': [chunk.score for chunk in result.candidates],
                })
        output.mkdir(parents=True, exist_ok=False)
        checkpoint = output / 'checkpoint.json'
        _write(checkpoint, {
            'version': 1, 'split': split, 'identity': confidence_runtime_identity(settings, snapshot),
            'corpus_hash': snapshot.corpus_hash, 'case_file_hash': sha256(CASES.read_bytes()).hexdigest(),
            'legacy_policy_identities': [policy_identity(settings, snapshot, STRATEGY, version=v) for v in (1, 2)],
            'legacy_policy_hash': None, 'rows': rows,
        })
        return checkpoint
    finally:
        if reranker is not None:
            reranker.close()
        if runtime is not None:
            runtime.close()
        database.close()


def _load_checkpoint(path: Path, split: str):
    raw = path.read_bytes()
    checkpoint = json.loads(raw)
    if (checkpoint['version'] != 1 or checkpoint['split'] != split
            or checkpoint['case_file_hash'] != sha256(CASES.read_bytes()).hexdigest()):
        raise ValueError('checkpoint split or annotations do not match')
    cases = _cases(split)
    rows = checkpoint['rows']
    if len(rows) != len(cases) or {row['id'] for row in rows} != set(cases):
        raise ValueError('checkpoint does not cover all cases')
    return checkpoint, sha256(raw).hexdigest()


def fit(checkpoint_path: Path, output: Path):
    checkpoint, digest = _load_checkpoint(checkpoint_path, 'calibration')
    fit_result = fit_calibration([(row['sufficient'], tuple(row['scores'])) for row in checkpoint['rows']])
    if output.exists():
        raise ValueError('refusing to overwrite a calibrated policy')
    output.parent.mkdir(parents=True, exist_ok=True)
    _write(output, {'version': 1, 'identity': checkpoint['identity'], 'fit_digest': digest, **fit_result})


def compare(checkpoint_path: Path, policy_path: Path, previous_path: Path, output: Path):
    checkpoint, digest = _load_checkpoint(checkpoint_path, 'test')
    new = EvidenceConfidencePolicy.load(policy_path, runtime_identity=checkpoint['identity'])
    previous_raw = previous_path.read_bytes()
    previous_hash = sha256(previous_raw).hexdigest()
    previous_identity = json.loads(previous_raw)['identity']
    if (previous_identity not in checkpoint['legacy_policy_identities']
            or checkpoint['legacy_policy_hash'] not in (None, previous_hash)):
        raise ValueError('previous policy does not match the archived evaluation')
    previous = ConfidencePolicy.from_bytes(previous_raw, expected_identity=previous_identity)
    old_threshold = previous.thresholds[STRATEGY]
    details = []
    for row in checkpoint['rows']:
        result = new.evaluate_scores(tuple(row['scores']))
        old_allowed = bool(row['scores'] and row['scores'][0] >= old_threshold)
        details.append({
            'id': row['id'], 'bucket': row['bucket'], 'answerable': row['answerable'], 'filters': row['filters'],
            'sufficient': row['sufficient'], 'top1': result.top1, 'margin': result.margin,
            'effective_count': result.effective_count, 'evidence_confidence': result.score,
            'new_allowed': result.allowed, 'old_allowed': old_allowed,
        })
    report = {'checkpoint_sha256': digest, 'new_policy_hash': new.policy_hash, 'cases': details}
    for label in ('new', 'old'):
        key = f'{label}_allowed'
        report[label] = {
            'sufficient_refused': sum(row['sufficient'] and not row[key] for row in details),
            'insufficient_allowed': sum(not row['sufficient'] and row[key] for row in details),
            'missing_allowed': sum(not row['answerable'] and row[key] for row in details),
            'allowed': sum(row[key] for row in details),
        }
    if output.exists():
        raise ValueError('refusing to overwrite a frozen comparison')
    output.parent.mkdir(parents=True, exist_ok=True)
    _write(output, report)
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    collect_parser = sub.add_parser('collect')
    collect_parser.add_argument('--split', choices=('calibration', 'test'), required=True)
    source_options = collect_parser.add_mutually_exclusive_group()
    source_options.add_argument('--from-ch04-directory', type=Path)
    source_options.add_argument('--live', action='store_true')
    collect_parser.add_argument('--output', type=Path, required=True)
    fit_parser = sub.add_parser('fit')
    fit_parser.add_argument('--checkpoint', type=Path, required=True)
    fit_parser.add_argument('--output', type=Path, required=True)
    comparison_parser = sub.add_parser('compare')
    comparison_parser.add_argument('--checkpoint', type=Path, required=True)
    comparison_parser.add_argument('--policy', type=Path, required=True)
    comparison_parser.add_argument('--previous-policy', type=Path)
    comparison_parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args(argv)
    if args.command == 'collect':
        if args.live:
            result = collect_live(split=args.split, output=args.output, settings=Settings())
        else:
            result = collect_archive(split=args.split, source=args.from_ch04_directory or _source(args.split),
                                     output=args.output, settings=Settings())
        print(result)
    elif args.command == 'fit':
        fit(args.checkpoint, args.output)
        print(args.output)
    else:
        previous = args.previous_policy or Path(Settings().rag_confidence_path)
        report = compare(args.checkpoint, args.policy, previous, args.output)
        print(json.dumps({'rows': len(report['cases']), 'old': report['old'], 'new': report['new']}, ensure_ascii=False))


if __name__ == '__main__':
    main()
