import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select

from retailq.errors import ServiceError
from retailq.flywheel.models import EvalRun


pytestmark = [pytest.mark.mysql, pytest.mark.anyio]


def report(*, mrr=0.8, faithfulness=0.5, corpus='v1'):
    return {
        'dataset_size': 80,
        'recall': {'1': 0.4, '3': 0.8, '5': 0.9, '10': 1.0},
        'mrr': mrr, 'faithfulness': faithfulness,
        'denominators': {'retrieval': 64, 'faithfulness': 1 if faithfulness is not None else 0},
        'answered': 1 if faithfulness is not None else 0, 'refused': 79 if faithfulness is not None else 80,
        'identity': {'comparability': 'fixed-gold-v1', 'corpus_hash': corpus},
    }


async def test_completed_eval_runs_once_under_retries(test_database, tmp_path):
    from retailq.flywheel.evaluation import FlywheelEvaluator

    calls = []

    async def execute(output):
        calls.append(output)
        if len(calls) == 1:
            raise ServiceError('judge_failure', 502, 'controlled failure')
        return report()

    evaluator = FlywheelEvaluator(test_database, execute=execute)
    with pytest.raises(ServiceError):
        await evaluator.run_evaluation(triggered_by='手动', run_key='same-run', output=tmp_path / 'run')
    with test_database.sessions() as session:
        assert session.scalar(select(func.count()).select_from(EvalRun)) == 0
    result = await evaluator.run_evaluation(triggered_by='手动', run_key='same-run', output=tmp_path / 'run')
    repeat = await evaluator.run_evaluation(triggered_by='手动', run_key='same-run', output=tmp_path / 'run')
    assert result.id == repeat.id and len(calls) == 2


async def test_two_runs_preserve_denominators_and_nulls(test_database, tmp_path):
    from retailq.flywheel.evaluation import FlywheelEvaluator, evaluation_timeline

    async def execute(output):
        return report() if output.name == 'manual' else report(mrr=0.7, faithfulness=None, corpus='v2')

    evaluator = FlywheelEvaluator(test_database, execute=execute)
    await evaluator.run_evaluation(triggered_by='手动', run_key='one', output=tmp_path / 'manual')
    await evaluator.run_evaluation(triggered_by='定时', run_key='two', output=tmp_path / 'scheduled')
    rows = evaluation_timeline(test_database, limit=10)
    assert [(row['triggered_by'], row['dataset_size']) for row in rows] == [('手动', 80), ('定时', 80)]
    assert rows[1]['metrics']['faithfulness'] is None
    assert rows[1]['metrics']['denominators'] == {'retrieval': 64, 'faithfulness': 0}
    assert rows[1]['changes']['mrr'] == pytest.approx(-0.1)
    assert rows[1]['changes']['faithfulness'] is None
    assert rows[1]['corpus_changed'] is True


async def test_polling_due_keeps_one_actual_current_run(test_database):
    from retailq.flywheel.evaluation import evaluation_due

    now = datetime(2026, 12, 1, 12, tzinfo=timezone.utc)
    assert evaluation_due(None, now, timedelta(days=1))
    assert evaluation_due(now - timedelta(days=8), now, timedelta(days=1))
    assert not evaluation_due(now - timedelta(hours=1), now, timedelta(days=1))


async def test_overlapping_triggers_do_not_write_duplicate_eval_receipts(test_database, tmp_path):
    from retailq.flywheel.evaluation import FlywheelEvaluator

    started, release = asyncio.Event(), asyncio.Event()

    async def execute(output):
        started.set()
        await release.wait()
        return report()

    evaluator = FlywheelEvaluator(test_database, execute=execute)
    first = asyncio.create_task(evaluator.run_evaluation(triggered_by='定时', run_key='timer', output=tmp_path))
    await started.wait()
    try:
        with pytest.raises(ServiceError) as exc:
            await evaluator.run_evaluation(triggered_by='手动', run_key='manual', output=tmp_path)
        assert exc.value.code == 'flywheel_evaluation_busy'
    finally:
        release.set()
        await first


def test_restore_finalizing_run_and_fork_changed_scheduled_identity(tmp_path):
    from retailq.flywheel.evaluation import _resumable_store
    from retailq.knowledge.evaluation.store import EvaluationStore

    path = tmp_path / 'round'
    identity = {'expected': 1, 'case_ids': ['A05'], 'strategies': ['hybrid_rerank'], 'policy_hash': 'old'}
    store = EvaluationStore.open_new(path, identity)
    store.checkpoint({'eval_id': 'A05', 'strategy': 'hybrid_rerank', 'phase': 'complete'})
    store.begin_finalization()
    assert _resumable_store(path, identity, scheduled=False).manifest()['status'] == 'completed'

    changed = {**identity, 'policy_hash': 'new'}
    with pytest.raises(ServiceError):
        _resumable_store(path, changed, scheduled=False)
    new_run = _resumable_store(path, changed, scheduled=True)
    assert new_run.root != path
    assert new_run.rows() == []
    assert _resumable_store(path, changed, scheduled=True).root == new_run.root


async def test_judge_provider_failure_is_retryable():
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    import httpx
    import openai

    from retailq.flywheel.evaluation import _TracedJudge

    error = openai.APIConnectionError(request=httpx.Request('POST', 'https://example.invalid'))
    judge = SimpleNamespace(judge=AsyncMock(side_effect=[error, 'score']))
    wrapped = _TracedJudge(judge)
    with pytest.raises(ServiceError) as exc:
        await wrapped.judge('示例', ())
    assert exc.value.code == 'flywheel_judge_unavailable'
    assert await wrapped.judge('示例', ()) == 'score'
