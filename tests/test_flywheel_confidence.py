from dataclasses import replace
import json
from types import SimpleNamespace

import pytest

from retailq.config import Settings
from retailq.errors import ServiceError
from retailq.knowledge.corpus import CorpusSnapshot
from retailq.knowledge.workflow_policy import workflow_policy_identity
from tests.test_rag_answer import retrieval


def test_gate_features_and_frozen_identity(tmp_path):
    from retailq.flywheel.confidence import EvidenceConfidencePolicy

    path = tmp_path / 'policy.json'
    identity = {'fixture': 'version-one'}
    path.write_text(json.dumps({
        'version': 1, 'identity': identity, 'fit_digest': 'a' * 64,
        'top1_scale': [0, 1], 'margin_scale': [0, 1],
        'evidence_floor': 0.6, 'weights': [5, 3, 2], 'threshold': 0.46,
    }), encoding='utf-8')
    policy = EvidenceConfidencePolicy.load(path, runtime_identity=identity)
    result = retrieval(2)
    result.candidates = (replace(result.candidates[0], score=0.86),
                         replace(result.candidates[0], rank=2, score=0.83),
                         replace(result.candidates[1], rank=3, score=0.85))
    decision = policy.evaluate(result)
    assert decision.top1 == 0.86
    assert decision.effective_count == 2
    assert decision.margin == pytest.approx(0.01)
    assert decision.score == pytest.approx(0.492)
    assert decision.allowed
    assert not policy.allows(retrieval(0))
    assert policy.evaluate(retrieval(1)).margin is None
    broken = retrieval(1)
    broken.candidates = (replace(broken.candidates[0], score=float('nan')),)
    with pytest.raises(ServiceError):
        policy.evaluate(broken)
    with pytest.raises(ServiceError):
        EvidenceConfidencePolicy.load(path, runtime_identity={'fixture': 'version-two'})


def test_fit_is_deterministic_and_uses_calibration_only():
    from retailq.flywheel.confidence import fit_calibration

    labels = [(True, (0.95, 0.72)), (False, (0.3, 0.28)), (False, ()), (True, (0.83,))]
    left = fit_calibration(labels)
    right = fit_calibration(list(reversed(labels)))
    assert left == right
    assert left['evidence_floor'] in {0.95, 0.72, 0.3, 0.28, 0.83}
    assert sum(left['weights']) == 10
    with pytest.raises(ValueError):
        fit_calibration([(False, ()), (False, (0.4,))])


def test_policy_pin_survives_approved_faq_append_only(tmp_path):
    from retailq.flywheel.confidence import resolve_policy_snapshot

    base = CorpusSnapshot(1, 'base', 'm', (), (1,), (), ((1, 'a'),), 'base-hash', (), 'base-build')
    newer = replace(base, generation=2, collection='newer', active_ids=(1, 2), approved_ids=(2,),
                    fingerprints=((1, 'a'), (2, 'b')), corpus_hash='newer-hash', build_id='newer-build')
    path = tmp_path / 'pinned.json'
    settings = Settings(_env_file=None, workflow_policy_single_confidence_path=str(path))
    policy = workflow_policy_identity(settings, base, 'policy_single')
    path.write_text(json.dumps({'identity': policy, 'calibrated': True, 'thresholds': {'policy_single': 0.55}}))
    corpus = SimpleNamespace(published_snapshot=lambda digest: base if digest == base.corpus_hash else None)
    assert resolve_policy_snapshot(settings, corpus, newer, 'policy_single') == base

    replaced = replace(newer, fingerprints=((1, 'changed'), (2, 'b')))
    with pytest.raises(ServiceError, match='校准'):
        resolve_policy_snapshot(settings, corpus, replaced, 'policy_single')


def test_new_pure_knowledge_policy_identity_accepts_only_added_approvals():
    from retailq.flywheel.confidence import confidence_runtime_identity

    base = CorpusSnapshot(1, 'base', 'model', (), (1,), (), ((1, 'a'),), 'a', (), 'a')
    added = replace(base, active_ids=(1, 2), approved_ids=(2,), fingerprints=((1, 'a'), (2, 'b')))
    amended = replace(added, fingerprints=((1, 'changed'), (2, 'b')))
    settings = Settings(_env_file=None)
    assert confidence_runtime_identity(settings, base) == confidence_runtime_identity(settings, added)
    assert confidence_runtime_identity(settings, base) != confidence_runtime_identity(settings, amended)
