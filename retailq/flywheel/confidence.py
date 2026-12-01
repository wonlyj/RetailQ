"""Calibrated evidence scoring for the workflow's hybrid rerank route."""
from dataclasses import asdict, dataclass
from hashlib import sha256
import json
from math import isfinite, nextafter, inf
from pathlib import Path
import re

from retailq.errors import ServiceError
from retailq.knowledge.answer import ConfidencePolicy
from retailq.knowledge.policy import policy_identity
from retailq.knowledge.retrieval_contracts import RetrievalResult
from retailq.knowledge.workflow_policy import MODES, workflow_policy_identity


ROOT = Path(__file__).resolve().parents[2]
STRATEGY = 'hybrid_rerank'


def _digest(value) -> str:
    return sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':'),
                             allow_nan=False).encode()).hexdigest()


def confidence_runtime_identity(settings, snapshot) -> dict:
    baseline = policy_identity(settings, snapshot, STRATEGY, version=2)
    approved = set(snapshot.approved_ids)
    base = {
        'model': snapshot.identity_hash,
        'sources': [asdict(source) for source in snapshot.sources],
        'fingerprints': sorted((key, value) for key, value in snapshot.fingerprints if key not in approved),
        'retired': sorted(snapshot.retired_ids),
    }
    return {
        'base_corpus_hash': _digest(base),
        'model': baseline['model'],
        'query_hash': baseline['query_hash'],
        'strategy': STRATEGY,
        'scorer': sha256(Path(__file__).read_text(encoding='utf-8').encode()).hexdigest(),
    }


def resolve_policy_snapshot(settings, corpus, active, mode):
    """Keep policy retrieval on its certified collection after appending reviewed FAQs."""
    if mode not in MODES:
        raise ValueError('unknown policy mode')
    path = Path(getattr(settings, 'workflow_' + mode + '_confidence_path'))
    if not path.is_absolute():
        path = ROOT / path
    try:
        raw = path.read_bytes()
        expected_hash = json.loads(raw)['identity']['corpus_hash']
        if not isinstance(expected_hash, str):
            raise ValueError('invalid policy corpus hash')
    except (OSError, ValueError, TypeError, KeyError) as exc:
        raise ServiceError('rag_policy_unavailable', 503, '请先完成第六章政策检索校准。') from exc
    if active.corpus_hash == expected_hash:
        ConfidencePolicy.from_bytes(raw, expected_identity=workflow_policy_identity(settings, active, mode))
        return active
    old = corpus.published_snapshot(expected_hash)
    if old is not None:
        old_ids, current_ids = set(old.active_ids), set(active.active_ids)
        old_approvals, active_approvals = set(old.approved_ids), set(active.approved_ids)
        current_fingerprints = dict(active.fingerprints)
        if (old.generation < active.generation and old.identity_hash == active.identity_hash
                and old.sources == active.sources and old.retired_ids == active.retired_ids
                and old_ids <= current_ids and old_approvals <= active_approvals
                and current_ids - old_ids == active_approvals - old_approvals
                and all(current_fingerprints.get(key) == value for key, value in old.fingerprints)):
            ConfidencePolicy.from_bytes(raw, expected_identity=workflow_policy_identity(settings, old, mode))
            return old
    raise ServiceError('rag_policy_unavailable', 503, '政策语料已变化，请重新完成第六章校准。')


def _invalid_policy() -> ServiceError:
    return ServiceError('rag_policy_unavailable', 503, '第 9 章置信度策略缺失或版本不一致，请先完成校准。')


def _number(value):
    return type(value) in (int, float) and isfinite(value)


def _scale(value: float, bounds: tuple[float, float]) -> float:
    low, high = bounds
    return 0.0 if low == high else min(1.0, max(0.0, (value - low) / (high - low)))


def _score(top1, margin, count, weights, top1_scale, margin_scale):
    features = (_scale(top1, top1_scale), count / 10, 0.0 if margin is None else _scale(margin, margin_scale))
    return sum(weight * value for weight, value in zip(weights, features, strict=True)) / 10


@dataclass(frozen=True)
class EvidenceConfidence:
    score: float | None
    threshold: float
    top1: float | None
    effective_count: int
    margin: float | None
    allowed: bool
    policy_hash: str


@dataclass(frozen=True)
class EvidenceConfidencePolicy:
    threshold: float
    evidence_floor: float
    weights: tuple[int, int, int]
    top1_scale: tuple[float, float]
    margin_scale: tuple[float, float]
    policy_hash: str

    @classmethod
    def load(cls, path: Path, *, runtime_identity: dict) -> 'EvidenceConfidencePolicy':
        try:
            raw = path.read_bytes()
            data = json.loads(raw)
            if data['version'] != 1 or data['identity'] != runtime_identity or not re.fullmatch(
                r'[0-9a-f]{64}', data['fit_digest'],
            ):
                raise ValueError('policy identity')
            floor, threshold = data['evidence_floor'], data['threshold']
            weights = tuple(data['weights'])
            top1_scale, margin_scale = tuple(data['top1_scale']), tuple(data['margin_scale'])
            if (not _number(floor) or not _number(threshold) or not 0 <= threshold <= nextafter(1, inf)
                    or len(weights) != 3 or sum(weights) != 10
                    or any(type(weight) is not int or weight < 1 for weight in weights)):
                raise ValueError('policy rule')
            for bounds in (top1_scale, margin_scale):
                if len(bounds) != 2 or not all(_number(value) for value in bounds) or bounds[0] > bounds[1]:
                    raise ValueError('scale bounds')
            return cls(threshold, floor, weights, top1_scale, margin_scale, sha256(raw).hexdigest())
        except (OSError, ValueError, TypeError, KeyError, OverflowError) as exc:
            raise _invalid_policy() from exc

    def evaluate(self, result: RetrievalResult) -> EvidenceConfidence:
        if result.strategy != STRATEGY:
            raise _invalid_policy()
        by_id = {}
        for item in sorted(result.candidates, key=lambda item: item.rank):
            if not _number(item.score):
                raise ServiceError('rerank_invalid_scores', 503, '精排成绩无效，请核查精排服务。')
            by_id.setdefault(item.id, item.score)
        return self.evaluate_scores(tuple(by_id.values())[:10])

    def evaluate_scores(self, scores: tuple[float, ...]) -> EvidenceConfidence:
        if not scores:
            return EvidenceConfidence(None, self.threshold, None, 0, None, False, self.policy_hash)
        if len(scores) > 10 or not all(_number(score) for score in scores):
            raise ServiceError('rerank_invalid_scores', 503, '精排成绩无效，请核查精排服务。')
        top1 = scores[0]
        margin = top1 - scores[1] if len(scores) > 1 else None
        count = sum(score >= self.evidence_floor for score in scores)
        score = _score(top1, margin, count, self.weights, self.top1_scale, self.margin_scale)
        return EvidenceConfidence(score, self.threshold, top1, count, margin, score >= self.threshold, self.policy_hash)

    def allows(self, result: RetrievalResult) -> bool:
        return self.evaluate(result).allowed


def fit_calibration(examples: list[tuple[bool, tuple[float, ...]]]) -> dict:
    if any(type(label) is not bool or label and not scores or len(scores) > 10
           or not all(_number(score) for score in scores) for label, scores in examples):
        raise ValueError('invalid calibration examples')
    positives = sum(label for label, _ in examples)
    negatives = len(examples) - positives
    if not positives or not negatives:
        raise ValueError('calibration requires both positive and negative evidence labels')
    top_scores = [scores[0] for _, scores in examples if scores]
    margins = [scores[0] - scores[1] for _, scores in examples if len(scores) >= 2]
    top1_scale = (min(top_scores), max(top_scores))
    margin_scale = (min(margins), max(margins)) if margins else (0.0, 0.0)
    floors = sorted({score for _, scores in examples for score in scores})
    best_key = None
    result = {}
    for floor in floors:
        rows = [(label, scores, sum(score >= floor for score in scores)) for label, scores in examples]
        for first in range(1, 9):
            for count in range(1, 10 - first):
                weights = (first, count, 10 - first - count)
                predictions = [
                    (label, _score(scores[0], scores[0] - scores[1] if len(scores) >= 2 else None,
                                   effective, weights, top1_scale, margin_scale))
                    for label, scores, effective in rows if scores
                ]
                boundaries = sorted({score for _, score in predictions} | {nextafter(1, inf)})
                for threshold in boundaries:
                    tp = sum(label and score >= threshold for label, score in predictions)
                    fp = sum(not label and score >= threshold for label, score in predictions)
                    # The integer numerator orders the balanced-accuracy candidates exactly.
                    key = (tp * negatives + (negatives - fp) * positives, tp)
                    if best_key is None or key > best_key:
                        best_key = key
                        result = {'evidence_floor': floor, 'threshold': threshold,
                                  'weights': list(weights), 'top1_scale': list(top1_scale),
                                  'margin_scale': list(margin_scale)}
    return result
