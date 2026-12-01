"""Freeze recall evidence and recover the fields retained by older turns."""
from collections.abc import Sequence
from math import isfinite

from retailq.knowledge.retrieval_contracts import RetrievalResult


def freeze_retrieved_chunks(result: RetrievalResult) -> list[dict]:
    top = sorted(result.candidates, key=lambda item: item.rank)[:3]
    ids = {item.id for item in top}
    sources = {chunk_id: source.key for source in result.snapshot.sources
               for chunk_id in source.chunk_ids if chunk_id in ids}
    return [
        {'chunk_id': item.id, 'rank': item.rank, 'score': item.score,
         'question': item.draft.questions, 'text': item.draft.answer,
         'source': sources.get(item.id, 'review')}
        for item in top
    ]


def recover_citations(citations, scores: Sequence = ()) -> dict:
    chunks = []
    for citation in citations if isinstance(citations, list) else []:
        if not isinstance(citation, dict):
            continue
        rank = citation.get('relevance_rank')
        chunk_id = citation.get('chunk_id')
        question, text = citation.get('questions'), citation.get('text')
        if (type(rank) is not int or not 1 <= rank <= 3 or type(chunk_id) is not int
                or not isinstance(question, str) or not isinstance(text, str)):
            continue
        score = scores[rank - 1] if rank <= len(scores) else None
        chunks.append({
            'rank': rank, 'chunk_id': chunk_id,
            'score': score if type(score) in (int, float) and isfinite(score) else None,
            'question': question, 'text': text, 'source': citation.get('source_key'),
        })
    chunks.sort(key=lambda item: item['rank'])
    return {'status': 'partial' if chunks else 'unavailable', 'chunks': chunks[:3]}


def recover_workflow_evidence(payload: dict) -> list[dict] | dict | None:
    if 'retrieved_chunks' in payload:
        return payload['retrieved_chunks']
    final = payload.get('final') or {}
    evidence = final.get('evidence') or {}
    if evidence.get('citations'):
        return recover_citations(evidence['citations'], evidence.get('scores') or ())
    if not final.get('gate') and payload.get('route') in {'smalltalk', 'business', 'complaint', 'other'}:
        return None
    return recover_citations([])
