"""Request-scoped instrumentation with one shared LangChain callback."""
import asyncio
from base64 import b64encode
from contextlib import ExitStack, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from hashlib import sha256
import logging
from urllib.parse import urlsplit

from retailq.observability.masking import mask_export, mask_trace


logger = logging.getLogger(__name__)
_ACTIVE = ContextVar('retailq_observation', default=None)


def _update(span, **fields):
    try:
        if span is not None:
            span.update(**fields)
    except Exception as exc:
        logger.warning('Langfuse span update failed: %s', type(exc).__name__)


@dataclass(frozen=True)
class TraceDestination:
    base_url: str
    public_key: str
    secret_key: str = field(repr=False)

    @classmethod
    def from_settings(cls, settings):
        base_url = settings.langfuse_base_url.rstrip('/')
        public_key = settings.langfuse_public_key.get_secret_value()
        secret_key = settings.langfuse_secret_key.get_secret_value()
        if not (base_url or public_key or secret_key):
            return None
        destination = urlsplit(base_url)
        host = (destination.hostname or '').rstrip('.').lower()
        if (not all((base_url, public_key, secret_key)) or destination.scheme not in ('http', 'https')
                or not host or host == 'langfuse.com' or host.endswith('.langfuse.com')
                or destination.username or destination.password or destination.query or destination.fragment):
            raise ValueError('Configure the self-hosted LANGFUSE_BASE_URL and project keys.')
        return cls(base_url, public_key, secret_key)


class TraceRuntime:
    def __init__(self, client=None, callbacks=(), http=None):
        self.client = client
        self.callbacks = list(callbacks)
        self.http = http

    @classmethod
    def from_settings(cls, settings, *, span_exporter=None):
        destination = TraceDestination.from_settings(settings)
        if destination is None:
            return cls()
        from langfuse import Langfuse
        from langfuse.langchain import CallbackHandler
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        from opentelemetry.sdk.trace import TracerProvider
        import httpx
        import requests

        http = httpx.Client(trust_env=False)
        if span_exporter is None:
            session = requests.Session()
            session.trust_env = False
            basic = b64encode(f'{destination.public_key}:{destination.secret_key}'.encode()).decode('ascii')
            span_exporter = OTLPSpanExporter(
                endpoint=f'{destination.base_url}/api/public/otel/v1/traces',
                headers={'Authorization': f'Basic {basic}', 'x-langfuse-ingestion-version': '4'},
                session=session, timeout=3,
            )
        client = Langfuse(
            base_url=destination.base_url, public_key=destination.public_key, secret_key=destination.secret_key,
            tracer_provider=TracerProvider(), tracing_enabled=True, sample_rate=1.0, timeout=3,
            mask=mask_trace, mask_otel_spans=mask_export, span_exporter=span_exporter, environment='retailq',
            httpx_client=http,
        )
        return cls(client, [CallbackHandler(public_key=destination.public_key)], http)

    @staticmethod
    def trace_id(turn_id):
        return sha256(f'retailq:turn:{turn_id}'.encode()).hexdigest()[:32]

    @contextmanager
    def _span(self, name, *, kind='span', **fields):
        if self.client is None:
            yield None
            return
        with ExitStack() as stack:
            try:
                span = stack.enter_context(self.client.start_as_current_observation(name=name, as_type=kind, **fields))
            except Exception as exc:
                logger.warning('Langfuse span start failed: %s', type(exc).__name__)
                span = None
            try:
                yield span
            except Exception as exc:
                _update(span, level='ERROR', status_message=type(exc).__name__)
                raise
            finally:
                try:
                    stack.close()
                except Exception as exc:
                    logger.warning('Langfuse span close failed: %s', type(exc).__name__)

    @contextmanager
    def turn(self, turn_id, *, conversation_id, phase, intent=None, confidence=None):
        with self._scope('retailq.request', 'chat', phase=phase, trace_context={'trace_id': self.trace_id(turn_id)},
                         metadata={'turnId': turn_id, 'conversationId': str(conversation_id)}):
            if intent:
                set_turn_intent(intent, confidence)
            yield

    @contextmanager
    def background(self, kind, name):
        with self._scope(name, kind):
            yield

    @contextmanager
    def _scope(self, name, kind, *, phase=None, trace_context=None, metadata=None):
        if self.client is None:
            yield
            return
        labels = {'traceKind': kind, **(metadata or {})}
        if phase:
            labels['phase'] = phase
        with self._span(name, trace_context=trace_context, metadata=labels) as root:
            token = _ACTIVE.set((self, root, labels))
            try:
                yield
            finally:
                try:
                    if root is not None and labels.get('intent'):
                        from langfuse import propagate_attributes

                        with propagate_attributes(metadata={key: labels[key] for key in ('intent', 'intentConfidence')
                                                            if labels.get(key) is not None}):
                            pass
                except Exception as exc:
                    logger.warning('Langfuse trace metadata update failed: %s', type(exc).__name__)
                finally:
                    _ACTIVE.reset(token)

    async def aclose(self):
        if self.client is not None:
            try:
                await asyncio.to_thread(self.client.shutdown)
            except Exception as exc:
                logger.warning('Langfuse shutdown failed: %s', type(exc).__name__)
            finally:
                self.http.close()


def set_turn_intent(intent, confidence):
    active = _ACTIVE.get()
    if active is not None:
        _, root, labels = active
        labels.update(intent=intent, intentConfidence=confidence)
        _update(root, metadata=dict(labels))


def callbacks_for_background():
    active = _ACTIVE.get()
    return {'callbacks': active[0].callbacks} if active and active[2].get('traceKind') != 'chat' else None


def tracing_enabled_for_turn():
    return _ACTIVE.get() is not None


def provider_usage(usage):
    if not isinstance(usage, dict):
        return {}
    fields = {'input': 'prompt_tokens', 'output': 'completion_tokens', 'total': 'total_tokens'}
    return {key: usage[source] for key, source in fields.items()
            if type(usage.get(source)) is int and usage[source] >= 0}


@contextmanager
def observe_step(name, *, kind='span', **fields):
    active = _ACTIVE.get()
    if not active:
        yield lambda **_: None
        return
    with active[0]._span(name, kind=kind, **fields) as span:
        yield lambda **updates: _update(span, **updates)
