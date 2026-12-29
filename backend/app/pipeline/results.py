"""What a run found and cost, in the shape the review screen needs. Used by the worker and by the public upload service."""

from __future__ import annotations

from .extract import ExtractionResult
from .flatten import FlatField


def source_boxes(result: ExtractionResult, f: FlatField) -> list[dict]:
    """The value's own place on the page, then the quote around it."""
    quote = result.boxes(f.char_start, f.char_end) if f.char_start is not None and f.char_end is not None else []
    value = result.boxes(*f.value_span) if f.value_span else []
    return [{**b, "kind": "value"} for b in value] + [{**b, "kind": "quote"} for b in quote[:12]]


def run_totals(attempts: list[dict]) -> dict:
    """Tokens, cost and latency across every call, failed ones included. None when any answered call is unknown."""

    def total(key: str):
        values = [a[key] for a in attempts if a["outcome"] == "success"]
        return None if not values or None in values else sum(values)

    cost = total("cost_usd")
    return {
        "input_tokens": total("input_tokens"),
        "output_tokens": total("output_tokens"),
        "cost_usd": None if cost is None else round(cost, 6),
        "llm_latency_ms": round(sum(a["latency_ms"] for a in attempts), 1) if attempts else None,
    }
