"""Structured FAQ draft and semantic match calls."""
from dataclasses import asdict, dataclass
from contextlib import nullcontext
from functools import partial

from anyio import to_thread
from pydantic import BaseModel, ConfigDict, Field

from retailq.errors import ServiceError
from retailq.knowledge.qa_gateway import OpenAIQAGateway, prompt


class NormalizedGap(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, str_strip_whitespace=True)
    question: str = Field(min_length=1, max_length=512)
    suggested_answer: str = Field(min_length=1, max_length=4000)


class _Match(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    matched_review_id: int | None = Field(ge=1)


@dataclass(frozen=True)
class PendingGap:
    review_id: int
    question: str


class FlywheelModel(OpenAIQAGateway):
    def __init__(self, settings, *, trace_runtime=None):
        super().__init__(settings)
        self.tracing = trace_runtime

    def _trace(self, name):
        return self.tracing.background('flywheel', name) if self.tracing else nullcontext()

    async def normalize(self, question: str, retrieved_chunks: list[dict]) -> NormalizedGap:
        with self._trace('normalize-gap'):
            return await to_thread.run_sync(partial(
                self._invoke, NormalizedGap, prompt('flywheel_normalize.txt'),
                {'raw_question': question, 'retrieved_chunks': retrieved_chunks},
            ))

    async def match(self, question: str, candidates: tuple[PendingGap, ...]) -> int | None:
        if not candidates:
            return None
        with self._trace('match-gap'):
            result = await to_thread.run_sync(partial(
                self._invoke, _Match, prompt('flywheel_dedup.txt'),
                {'normalized_question': question, 'pending': [asdict(candidate) for candidate in candidates]},
            ))
        if result.matched_review_id is not None and not any(
            candidate.review_id == result.matched_review_id for candidate in candidates
        ):
            raise ServiceError('flywheel_match_invalid', 502, '查重结果指向候选队列之外，请重试。')
        return result.matched_review_id
