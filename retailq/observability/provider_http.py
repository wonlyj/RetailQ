"""Observe retrieval model HTTP calls without changing versioned scoring adapters."""
from retailq.knowledge.embedding import SiliconFlowEmbedding
from retailq.knowledge.rerank import Reranker
from retailq.observability.tracing import observe_step, provider_usage, tracing_enabled_for_turn


class ObservedProviderHTTP:
    def __init__(self, client, operation):
        self.client = client
        self.operation = operation

    def close(self):
        self.client.close()

    def post(self, url, **kwargs):
        if not tracing_enabled_for_turn():
            return self.client.post(url, **kwargs)
        payload = kwargs['json']
        kind = 'embedding' if self.operation == 'embedding' else 'generation'
        with observe_step(f'siliconflow-{self.operation}', kind=kind, model=payload['model'], input=payload) as record:
            response = self.client.post(url, **kwargs)
            if not response.is_success:
                record(level='ERROR', status_message=f'HTTP {response.status_code}')
                return response
            try:
                data = response.json()
            except ValueError:
                return response
            if isinstance(data, dict):
                self._record_usage(data, record)
            return response

    def _record_usage(self, data, record):
        usage = provider_usage(data.get('usage'))
        if self.operation == 'embedding':
            vectors = data.get('data')
            record(output={'vectors': len(vectors)} if isinstance(vectors, list) else None, usage_details=usage)
            return
        meta = data.get('meta')
        tokens = meta.get('tokens') if isinstance(meta, dict) else None
        if not usage and isinstance(tokens, dict):
            usage = provider_usage({'prompt_tokens': tokens.get('input_tokens'),
                                    'completion_tokens': tokens.get('output_tokens')})
        record(output=data.get('results'), usage_details=usage)


class ObservedSiliconFlowEmbedding(SiliconFlowEmbedding):
    def __init__(self, settings, budget, *, transport=None):
        super().__init__(settings, budget, transport=transport)
        self.http = ObservedProviderHTTP(self.http, 'embedding')


class ObservedReranker(Reranker):
    def __init__(self, base_url, api_key, *, proxy=None, timeout_seconds=20, transport=None):
        super().__init__(base_url, api_key, proxy=proxy, timeout_seconds=timeout_seconds, transport=transport)
        self.client = ObservedProviderHTTP(self.client, 'rerank')
