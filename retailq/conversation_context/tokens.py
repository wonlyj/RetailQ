"""One calibrated estimate for reservations, projections and actual requests."""
import json
import math

from langchain_core.messages import AIMessage, ToolMessage,convert_to_openai_messages

from retailq.config import Settings
from retailq.errors import ServiceError
from retailq.conversation_context.contracts import ContextBudget


class TokenEstimator:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.chinese_ratio = settings.context_chinese_token_ratio
        self.ascii_ratio = settings.context_ascii_chars_per_token

    def text(self, value: str) -> int:
        ascii_count = sum(ord(c) < 128 for c in value)
        unicode_count = sum(128 <= ord(c) <= 0xffff for c in value)
        astral_count = len(value) - ascii_count - unicode_count
        return math.ceil(ascii_count / self.ascii_ratio + unicode_count * self.chinese_ratio + astral_count * 4)

    def messages(self, messages, tool_schemas=()) -> int:
        return self.wire(convert_to_openai_messages(list(messages)),tool_schemas)

    def wire(self,messages,tool_schemas=()) -> int:
        cost = 0
        for message in messages:
            content = message.get('content') or ''
            if not isinstance(content, str):
                content = json.dumps(content, ensure_ascii=False, separators=(',', ':'))
            cost += 8 + self.text(content)
            if message.get('tool_calls'):
                cost += self.text(json.dumps(message['tool_calls'], ensure_ascii=False, separators=(',', ':')))
            if message.get('tool_call_id'):
                cost += self.text(message['tool_call_id'])
            if message.get('name'):
                cost += self.text(message['name'])
        if tool_schemas:
            cost += self.text(json.dumps(list(tool_schemas), ensure_ascii=False, separators=(',', ':')))
        return cost


def calculate_budget(settings: Settings, *, static_prefix_tokens: int, summary_tokens: int = 0) -> ContextBudget:
    breakdown = {
        'static': max(settings.context_static_reserve, static_prefix_tokens),
        'evidence': settings.knowledge_top_k * settings.context_evidence_per_chunk_tokens,
        'summaries': max(settings.context_summary_reserve, summary_tokens),
        'output': settings.max_output_tokens,
        'safety': settings.token_safety_margin,
        'current_input': settings.max_user_input_tokens,
        'react_peak': settings.workflow_max_tool_steps * (settings.tool_result_max_tokens + settings.context_tool_call_tokens),
    }
    steady = settings.max_user_input_tokens + settings.max_output_tokens + settings.tool_result_max_tokens + settings.context_tool_call_tokens
    available = settings.context_window_tokens - sum(breakdown.values())
    history = max(0, min(settings.context_keep_turns * steady, available))
    breakdown['available_history'] = available
    return ContextBudget(settings.context_window_tokens, history, max(0, history * 7 // 10 - 1),
                         history * 3 // 10, steady, breakdown)


def validate_context_budget(budget: ContextBudget) -> None:
    if budget.history_tokens < budget.steady_turn_tokens:
        raise ServiceError('context_budget_insufficient', 422, '上下文预算不足：窗口扣除固定开销与单轮峰值后，无法容纳一轮历史。')
