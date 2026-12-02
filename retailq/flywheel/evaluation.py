"""Persist full scheduled or manual rounds of the chapter-four evaluation."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from functools import partial
from hashlib import sha256
import json
import logging
from pathlib import Path
from typing import Literal

from anyio import from_thread, to_thread
from langchain_core.runnables import RunnableLambda
import openai
from sqlalchemy import select

from retailq.errors import ServiceError
from retailq.flywheel.confidence import EvidenceConfidencePolicy, STRATEGY, confidence_runtime_identity
from retailq.flywheel.locks import try_mysql_lock
from retailq.flywheel.models import EvalRun
from retailq.knowledge.corpus import _write
from retailq.knowledge.evaluation.store import EvaluationStore
from retailq.observability.tracing import TraceRuntime, callbacks_for_background
from retailq.repositories import database_errors


ROOT = Path(__file__).resolve().parents[2]
CASES = ROOT / 'evals/ch04_cases.jsonl'
logger = logging.getLogger(__name__)


def _sha(path: Path) -> str:
    return sha256(path.read_bytes()).hexdigest()


def evaluation_due(last_scheduled_at: datetime | None, now: datetime, interval: timedelta) -> bool:
    return last_scheduled_at is None or now - last_scheduled_at >= interval


def _resumable_store(output, identity, *, scheduled):
    store = EvaluationStore(output)
    if output.exists() and store.manifest()['identity'] != identity:
        if not scheduled:
            raise ServiceError('flywheel_eval_identity_changed', 409, '评估语料或配置已变化，请新开完整轮次。')
        digest = sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()[:16]
        output = output.with_name(f'{output.name}-{digest}')
        store = EvaluationStore(output)
    if not output.exists():
        return EvaluationStore.open_new(output, identity)
    manifest = store.manifest()
    if manifest['identity'] != identity:
        raise ServiceError('flywheel_eval_identity_changed', 409, '评估语料或配置已变化，请新开完整轮次。')
    if manifest['status'] == 'finalizing':
        store.finish_finalization()
    elif manifest['status'] != 'completed':
        return EvaluationStore.resume(output, identity)
    return store


class _TracedJudge:
    def __init__(self, judge):
        async def judge_with_receipt(inputs):
            answer, citations = inputs
            try:
                return await judge.judge(answer, citations)
            except (openai.APIError, TimeoutError):
                raise ServiceError('flywheel_judge_unavailable', 503, '评估评分服务暂时不可用，请稍后重试。') from None

        self.runnable = RunnableLambda(judge_with_receipt, name='faithfulness-judge')

    async def judge(self, answer, citations):
        return await self.runnable.ainvoke((answer, citations), config=callbacks_for_background())


class FlywheelEvaluator:
    def __init__(self, database, settings=None, *, tracing=None, execute=None):
        self.database, self.settings = database, settings
        self.tracing = tracing if tracing is not None else TraceRuntime()
        self.execute = execute

    async def run_evaluation(self, *, triggered_by: Literal['定时', '手动'], run_key: str, output: Path) -> EvalRun:
        if triggered_by not in ('定时', '手动') or not run_key or len(run_key) > 100:
            raise ValueError('invalid evaluation trigger or key')
        return await to_thread.run_sync(partial(self._run_locked, triggered_by, run_key, output))

    @database_errors
    def _run_locked(self, triggered_by, run_key, output):
        with try_mysql_lock(self.database, 'evaluation') as acquired:
            if not acquired:
                raise ServiceError('flywheel_evaluation_busy', 409, '已有一轮评估正在进行。')
            with self.database.sessions() as session:
                existing = session.scalar(select(EvalRun).where(EvalRun.metrics['run_key'].as_string() == run_key))
                if existing is not None:
                    if existing.triggered_by != triggered_by:
                        raise ServiceError('flywheel_evaluation_conflict', 409, '轮次标识已用于不同的触发方式。')
                    return existing
                if triggered_by == '定时' and self.settings is not None:
                    last = session.scalar(self._scheduled_rows())
                    interval = timedelta(seconds=self.settings.flywheel_eval_interval_seconds)
                    if last is not None and not evaluation_due(last.created_at, datetime.now(timezone.utc).replace(tzinfo=None), interval):
                        return last
            execute = self.execute or partial(self._execute_live, scheduled=triggered_by == '定时')
            metrics = from_thread.run(execute, output)
            with self.database.sessions.begin() as session:
                saved = EvalRun(triggered_by=triggered_by, dataset_size=metrics['dataset_size'],
                                metrics={**metrics, 'run_key': run_key},
                                created_at=datetime.now(timezone.utc).replace(tzinfo=None))
                session.add(saved)
                session.flush()
                return saved

    async def _execute_live(self, output: Path, *, scheduled):
        from retailq.knowledge.answer import prepare_bundle, rag_answer_prompt
        from retailq.knowledge.evaluation.contracts import load_cases
        from retailq.knowledge.evaluation.judge import FaithfulnessJudge
        from retailq.knowledge.evaluation.report import build_report
        from retailq.knowledge.evaluation.runner import EvaluationRunner
        from retailq.knowledge.query import QueryNormalizer
        from retailq.knowledge.rag_gateway import OpenAIRAGGateway
        from retailq.knowledge.retrieval import RetrievalEngine
        from retailq.knowledge.runtime import KnowledgeRuntime

        settings = self.settings.model_copy(update={'knowledge_enabled': True})
        if not settings.is_ready or not settings.is_knowledge_configured or not settings.effective_rerank_key:
            raise ServiceError('flywheel_evaluation_not_configured', 503, '定期评估需要模型、向量索引及精排服务。')
        runtime = await to_thread.run_sync(partial(KnowledgeRuntime.open, settings, self.database))
        reranker = gateway = judge = None
        try:
            snapshot = runtime.corpus.active()
            mapped = await to_thread.run_sync(partial(load_cases, CASES, snapshot, repository=runtime.service.repository))
            cases = tuple(case for case in mapped if case.case.split == 'test')
            path = Path(settings.flywheel_confidence_path)
            if not path.is_absolute():
                path = ROOT / path
            policy = EvidenceConfidencePolicy.load(path, runtime_identity=confidence_runtime_identity(settings, snapshot))
            prompt = rag_answer_prompt()
            comparability = {
                'dataset_sha256': _sha(CASES), 'strategy': STRATEGY, 'metric_version': 'ch04-v1',
                'judge_model': settings.openai_model, 'knowledge_top_k': min(10, settings.knowledge_top_k),
            }
            identity = {
                'split': 'test', 'expected': len(cases), 'case_ids': [case.case.eval_id for case in cases],
                'strategies': [STRATEGY], 'collection': snapshot.collection, 'corpus_hash': snapshot.corpus_hash,
                'policy_hash': policy.policy_hash, 'comparability': comparability, 'model': settings.openai_model,
                'prompt_hash': sha256(prompt.encode()).hexdigest(),
            }
            store = _resumable_store(output, identity, scheduled=scheduled)
            output = store.root
            if store.manifest()['status'] != 'completed':
                synonyms = json.loads((ROOT / 'examples/knowledge/synonyms.json').read_bytes())['terms']
                normalizer = QueryNormalizer(runtime.query_gateway.normalize, synonyms)
                reranker = runtime.new_reranker()
                gateway = OpenAIRAGGateway(settings)
                judge = FaithfulnessJudge(settings)
                with self.tracing.background('evaluation', 'retailq.evaluation'), runtime.vectors.open(snapshot.collection) as vectors:
                    engine = RetrievalEngine(runtime.service.repository, runtime.embedding, vectors, reranker)
                    runner = EvaluationRunner(
                        snapshot=snapshot, normalize=normalizer.understand, retrieve=engine.retrieve,
                        gateway=gateway, judge=_TracedJudge(judge), store=store, policy=policy, strategies=(STRATEGY,),
                        timeout_seconds=settings.knowledge_query_timeout_seconds,
                        bundle_factory=lambda result: prepare_bundle(
                            replace(result, candidates=result.candidates[:min(10, settings.knowledge_top_k)]),
                            system_prompt=prompt, input_budget=settings.input_budget,
                        ),
                    )
                    await runner.run(cases, split='test')
                store.complete()
            rows = store.rows()
            report = build_report(rows, split='test', expected=len(cases))
            if not report['complete'] or {row['eval_id'] for row in rows} != set(identity['case_ids']):
                raise ValueError('evaluation receipts incomplete')
            _write(output / 'report.json', {**report, 'identity': identity, 'failures': store.errors()})
            summary = report['overall'][STRATEGY]
            return {
                'dataset_size': len(cases), 'recall': summary['recall'], 'mrr': summary['mrr'],
                'faithfulness': summary['faithfulness_macro'], 'answered': summary['answered'], 'refused': summary['refused'],
                'denominators': {
                    'retrieval': sum(row['metrics']['mrr'] is not None for row in rows),
                    'faithfulness': sum(row.get('status') == 'answered' and row.get('faithfulness') is not None for row in rows),
                },
                'identity': identity, 'report_sha256': _sha(output / 'report.json'),
            }
        finally:
            if judge is not None:
                await judge.aclose()
            if gateway is not None:
                await gateway.aclose()
            if reranker is not None:
                reranker.close()
            await to_thread.run_sync(runtime.close)

    @database_errors
    def _last_scheduled(self):
        with self.database.sessions() as session:
            run = session.scalar(self._scheduled_rows())
            return run.created_at if run else None

    @staticmethod
    def _scheduled_rows():
        return select(EvalRun).where(EvalRun.triggered_by == '定时').order_by(
            EvalRun.created_at.desc(), EvalRun.id.desc(),
        ).limit(1)

    async def run_due(self, output_root: Path):
        interval = timedelta(seconds=self.settings.flywheel_eval_interval_seconds)
        now = datetime.now(timezone.utc)
        last = await to_thread.run_sync(self._last_scheduled)
        if not evaluation_due(last.replace(tzinfo=timezone.utc) if last else None, now, interval):
            return
        slot = int(now.timestamp()) // int(interval.total_seconds())
        key = f'scheduled-{slot}'
        from retailq.knowledge.corpus import CorpusStore
        corpus = CorpusStore(Path(self.settings.knowledge_data_dir), None)
        snapshot = await to_thread.run_sync(corpus.active)
        await self.run_evaluation(triggered_by='定时', run_key=key, output=output_root / (key + '-' + snapshot.corpus_hash[:12]))


@database_errors
def evaluation_timeline(database, *, limit: int) -> list[dict]:
    with database.sessions() as session:
        runs = list(session.scalars(select(EvalRun).order_by(EvalRun.created_at.desc(), EvalRun.id.desc()).limit(limit)))
    result = []
    previous = None
    for run in reversed(runs):
        scores = run.metrics
        comparable = previous is not None and all(previous['identity'].get(key) == scores['identity'].get(key)
                                                  for key in ('comparability', 'policy_hash', 'prompt_hash', 'model'))
        comparables = {'mrr': scores['mrr'], 'faithfulness': scores['faithfulness'],
                       **{f'recall@{key}': value for key, value in scores['recall'].items()}}
        before = {} if not comparable else {
            'mrr': previous['mrr'], 'faithfulness': previous['faithfulness'],
            **{f'recall@{key}': value for key, value in previous['recall'].items()},
        }
        changes = {key: value - before[key] if value is not None and before.get(key) is not None else None
                   for key, value in comparables.items()}
        result.append({
            'id': str(run.id), 'triggered_by': run.triggered_by,
            'created_at': run.created_at.replace(tzinfo=timezone.utc).isoformat(),
            'dataset_size': run.dataset_size, 'metrics': scores, 'changes': changes, 'comparable_to_prior': comparable,
            'corpus_changed': previous is not None and previous['identity']['corpus_hash'] != scores['identity']['corpus_hash'],
        })
        previous = scores
    return result
