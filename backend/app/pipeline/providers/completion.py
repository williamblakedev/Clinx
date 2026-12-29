"""What one provider call returned, and what it cost."""

from __future__ import annotations

from dataclasses import dataclass, field

# USD per million tokens (input, output). Checked 2026-12-28: https://platform.claude.com/docs/en/about-claude/pricing
# A model that isn't listed has an unknown cost, never zero. Longest matching prefix wins.
PRICES: dict[str, tuple[float, float]] = {
    "claude-fable-5-2": (8, 40), "claude-fable-5": (10, 50),
    "claude-opus-5-6": (4, 20), "claude-opus-5-5": (4, 20), "claude-opus-5": (5, 25),
    "claude-opus-4-8": (5, 25), "claude-opus-4-7": (5, 25), "claude-opus-4-6": (5, 25),
    "claude-sonnet-5": (2, 10), "claude-sonnet-4-6": (3, 15),
    "claude-haiku-5-5": (0.10, 0.50), "claude-haiku-4-5": (1, 5),
}
_HAIKU_LONG = (0.50, 2.50)  # Haiku 5.5 with a prompt over 100,000 tokens


def cost_usd(model: str, input_tokens: int, output_tokens: int) -> float | None:
    match = max((p for p in PRICES if model == p or model.startswith(p + "-")), key=len, default=None)
    if match is None:
        return None
    price = _HAIKU_LONG if match == "claude-haiku-5-5" and input_tokens > 100_000 else PRICES[match]
    return (input_tokens * price[0] + output_tokens * price[1]) / 1e6


@dataclass
class Completion:
    text: str
    model: str  # the model that answered, which may not be the one requested
    # (model, input tokens, output tokens) for every billed attempt, declined ones included
    billed: list[tuple[str, int, int]] = field(default_factory=list)

    @property
    def input_tokens(self) -> int:
        return sum(b[1] for b in self.billed)

    @property
    def output_tokens(self) -> int:
        return sum(b[2] for b in self.billed)

    @property
    def cost(self) -> float | None:
        costs = [cost_usd(*b) for b in self.billed]
        return None if not costs or None in costs else sum(costs)
