from dataclasses import dataclass
from typing import Any

from langchain_core.messages import AnyMessage


@dataclass(frozen=True)
class ContextBudget:
    window_tokens: int
    history_tokens: int
    layer1_tokens: int
    layer2_tokens: int
    steady_turn_tokens: int
    breakdown: dict[str, int]


@dataclass(frozen=True)
class SummarySegment:
    segment_no: int
    from_msg_id: int
    upto_msg_id: int
    content: str
    input_tokens_estimate: int
    output_tokens_estimate: int


@dataclass(frozen=True)
class ActionReceiptEvent:
    event_id: str
    action_id: str
    occurred_at: str
    payload: dict
    bound_user_message_id: int


@dataclass(frozen=True)
class ContextTurn:
    turn_id: str
    user_message_id: int
    final_message_id: int | None
    messages: tuple[AnyMessage, ...]
    status: str
    action_event_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class ContextSnapshot:
    conversation_id: int
    user_id: str
    summary_upto_msg_id: int | None
    layer1_from_msg_id: int | None
    summaries: tuple[SummarySegment, ...] = ()
    turns: tuple[ContextTurn, ...] = ()


@dataclass(frozen=True)
class SummaryBatch:
    batch_id: str
    conversation_id: int
    user_id: str
    expected_summary_upto_msg_id: int | None
    from_msg_id: int
    upto_msg_id: int
    captured_layer1_from_msg_id: int
    messages: tuple[AnyMessage, ...]
    prior_summaries: tuple[SummarySegment, ...]
    input_tokens_estimate: int
    layer2_tokens: int = 0
    layer2_budget: int = 0


@dataclass(frozen=True)
class SummaryResult:
    content: str
    input_tokens_estimate: int
    output_tokens_estimate: int


@dataclass(frozen=True)
class ContextProjection:
    snapshot_id: str
    budget: ContextBudget
    summaries: tuple[SummarySegment, ...]
    layer2_messages: tuple[AnyMessage, ...]
    layer1_messages: tuple[AnyMessage, ...]
    current_messages: tuple[AnyMessage, ...]
    pending_omitted: tuple[tuple[int, int], ...]
    summary_batch: SummaryBatch | None
    layer1_from_msg_id: int
    summary_upto_msg_id: int | None


@dataclass(frozen=True)
class InvocationContext:
    messages: tuple[AnyMessage, ...]
    tool_schemas: tuple[dict, ...]
    input_tokens_estimate: int
    stage: str
    snapshot_id: str
    metadata: dict
