"""Immutable definitions; invocation identity lives in request-bound contexts."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Literal, TYPE_CHECKING

if TYPE_CHECKING:
    from langchain_core.tools import BaseTool
    from retailq.tools.runtime import ToolContext


@dataclass(frozen=True)
class ToolKey:
    source: Literal['builtin', 'mcp']
    name: str
    server: str | None = None


@dataclass(frozen=True)
class ToolPolicy:
    access: Literal['read', 'write', 'deny']
    retry_safe: bool = False
    timeout_seconds: float | None = None
    result_fields: tuple[str, ...] = ()
    enum_labels: dict[str, dict[str, str]] | None = None
    agent_visible: bool = True


@dataclass(frozen=True)
class ToolDefinition:
    key: ToolKey
    description: str
    input_schema: dict
    bind: Callable[[object, ToolContext], BaseTool]
    policy: ToolPolicy


@dataclass(frozen=True)
class ToolSnapshot:
    definitions: tuple[ToolDefinition, ...]
    fingerprint: str
    diagnostics: tuple[dict, ...] = ()


@dataclass(frozen=True)
class ValidationIssue:
    path: str
    constraint: str
    message: str


@dataclass(frozen=True)
class Preflight:
    definition: ToolDefinition | None
    arguments: dict | None
    issues: tuple[ValidationIssue, ...]
    denial: str | None


@dataclass(frozen=True)
class ConfirmationGrant:
    source: Literal['button', 'chat']
    conversation_id: int
    user_id: str
    turn_id: str
    tool_call_id: str
    arguments_hash: str
    definition_hash: str
    interrupt_id: str | None


@dataclass
class ToolContext:
    conversation_id: int
    user_id: str
    tool_call_id: str | None = None
    raw_question: str | None = None
    retrieval_result: object | None = None
    turn_id: str | None = None
    user_message_id: int | None = None
    confirmation_grant: ConfirmationGrant | None = None


@dataclass(frozen=True)
class ToolOutcome:
    payload: dict
    receipt_state: Literal['unrecorded','persisted','pending'] = 'unrecorded'
