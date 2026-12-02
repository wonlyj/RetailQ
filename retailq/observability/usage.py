"""Report actual ingested model usage, attributed to the request's final intent."""
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class TraceIntent:
    trace_id: str
    intent: str | None


@dataclass(frozen=True)
class GenerationUsage:
    trace_id: str
    generation_id: str
    input_tokens: int | None
    output_tokens: int | None
    total_tokens: int | None


@dataclass
class IntentUsage:
    intent: str
    requests: int = 0
    generations: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0
    missing_usage: int = 0


def summarize_intent_usage(
    traces: Iterable[TraceIntent], generations: Iterable[GenerationUsage],
) -> list[IntentUsage]:
    by_trace = {}
    for trace in traces:
        if trace.intent or trace.trace_id not in by_trace:
            by_trace[trace.trace_id] = trace.intent or '未识别'
    by_intent = {}
    for label in by_trace.values():
        by_intent.setdefault(label, IntentUsage(label)).requests += 1

    seen = set()
    for item in generations:
        label = by_trace.get(item.trace_id)
        key = (item.trace_id, item.generation_id)
        if label is None or key in seen:
            continue
        seen.add(key)
        row = by_intent[label]
        row.generations += 1
        row.input_tokens += item.input_tokens or 0
        row.output_tokens += item.output_tokens or 0
        complete = item.input_tokens is not None and item.output_tokens is not None
        if item.total_tokens is not None:
            row.total_tokens += item.total_tokens
        elif complete:
            row.total_tokens += item.input_tokens + item.output_tokens
        if not complete:
            row.missing_usage += 1
    return sorted(by_intent.values(), key=lambda row: (-row.total_tokens, row.intent))


def _token(value) -> int | None:
    return value if type(value) is int and value >= 0 else None


def _direction_tokens(usage: dict, direction: str) -> int | None:
    base = _token(usage.get(direction))
    if base is None:
        return None
    # The Langfuse callback makes cached/reasoning buckets disjoint from base.
    # Priority tiers overlap with the base and must not be added again.
    return base + sum(_token(value) or 0 for key, value in usage.items()
                      if key.startswith(direction + '_') and key != direction + '_priority'
                      and not key.startswith(direction + '_priority_'))


class LangfuseUsageReader:
    def __init__(self, client):
        self.client = client

    def observations(self, **filters):
        seen = set()
        cursor = None
        while True:
            params = {**filters, 'limit': 100}
            if cursor is not None:
                params['cursor'] = cursor
            result = self.client.get('/api/public/v2/observations', params=params)
            result.raise_for_status()
            response = result.json()
            yield from response['data']
            cursor = response['meta'].get('cursor')
            if not cursor:
                return
            if cursor in seen:
                raise ValueError('Langfuse pagination repeated a cursor')
            seen.add(cursor)

    def summarize(self, *, since: datetime, until: datetime) -> list[IntentUsage]:
        return summarize_intent_usage(*self.read_usage(since=since, until=until))

    def read_usage(self, *, since: datetime, until: datetime) -> tuple[list[TraceIntent], list[GenerationUsage]]:
        if since.utcoffset() is None or until.utcoffset() is None or since >= until:
            raise ValueError('expected an increasing timezone-aware interval')
        roots = list(self.observations(
            name='retailq.request', fields='basic,metadata',
            fromStartTime=since.isoformat(), toStartTime=until.isoformat(),
        ))
        traces = {}
        for root in roots:
            metadata = root.get('metadata') or {}
            if metadata.get('traceKind') == 'chat' and metadata.get('phase') == 'chat':
                trace_id = root['traceId']
                intent = metadata.get('intent')
                if isinstance(intent, str) and intent.strip() or trace_id not in traces:
                    traces[trace_id] = intent if isinstance(intent, str) else None

        def generations():
            for trace_id in traces:
                for item in self.observations(traceId=trace_id, fields='basic,usage'):
                    if item.get('type') not in ('GENERATION', 'EMBEDDING'):
                        continue
                    usage = item.get('usageDetails') or {}
                    yield GenerationUsage(trace_id, item['id'], _direction_tokens(usage, 'input'),
                                          _direction_tokens(usage, 'output'), _token(usage.get('total')))

        return [TraceIntent(key, intent) for key, intent in traces.items()], list(generations())
