from dataclasses import dataclass


@dataclass(frozen=True)
class ContextBudget:
    window_tokens: int
    history_tokens: int
    layer1_tokens: int
    layer2_tokens: int
    steady_turn_tokens: int
    breakdown: dict[str, int]
