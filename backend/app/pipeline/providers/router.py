"""Model routing layer: per-org/per-document provider resolution with a
retry + fallback chain (Anthropic -> OpenAI -> retry queue).

The ``LLMProvider`` protocol is the unified interface; concrete providers live
in their own modules and are dispatched by :func:`registry.call_provider`.
"""

from __future__ import annotations

import random
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from ...config import get_settings
from .completion import Completion

settings = get_settings()


class LLMProvider(Protocol):
    def extract(self, document_chunk: str, schema: str) -> str:  # pragma: no cover - interface
        ...


@dataclass(frozen=True)
class ProviderChoice:
    provider: str
    model: str

    def label(self) -> str:
        return f"{self.provider}:{self.model}"


class AllProvidersFailed(RuntimeError):
    """Raised when every provider in the chain has been exhausted."""


def default_model_for(provider: str) -> str:
    return {
        "anthropic": settings.anthropic_model,
        "openai": settings.openai_model,
    }.get(provider, settings.llm_model or "")


def provider_configured(provider: str) -> bool:
    """Return True when the provider has credentials available."""
    p = provider.lower()
    if p == "anthropic":
        return bool(settings.anthropic_api_key.strip())
    if p == "openai":
        return bool(settings.openai_api_key.strip())
    return False


def model_for(provider: str, override: str | None) -> str:
    if override:
        return override
    if provider == settings.llm_provider.lower() and settings.llm_model:
        return settings.llm_model
    return default_model_for(provider)


def resolve_chain(
    *,
    doc_provider: str | None = None,
    doc_model: str | None = None,
    org_provider: str | None = None,
    org_model: str | None = None,
) -> list[ProviderChoice]:
    """Resolve the ordered provider chain.

    Precedence for the primary provider/model: per-document -> per-org -> global.
    Fallback providers (default: OpenAI) are tried if the primary fails.
    """
    primary_provider = (doc_provider or org_provider or settings.llm_provider).lower()
    if not provider_configured(primary_provider):
        raise ValueError(
            f"Primary LLM provider '{primary_provider}' is not configured (missing API key)"
        )
    primary_model = model_for(primary_provider, doc_model or org_model)
    chain = [ProviderChoice(primary_provider, primary_model)]

    for fp in settings.fallback_provider_list:
        fp = fp.lower()
        if (
            fp in ("ollama",)
            or fp == primary_provider
            or any(c.provider == fp for c in chain)
            or not provider_configured(fp)
        ):
            continue
        chain.append(ProviderChoice(fp, model_for(fp, None)))

    return chain


def is_transient(exc: Exception) -> bool:
    """Heuristic: should this failure be retried (vs. advancing providers)?"""
    status = getattr(exc, "status_code", None)
    if status is None:
        resp = getattr(exc, "response", None)
        status = getattr(resp, "status_code", None)
    if status in (408, 409, 425, 429, 500, 502, 503, 504):
        return True
    name = type(exc).__name__.lower()
    transient_markers = (
        "timeout",
        "connection",
        "ratelimit",
        "serviceunavailable",
        "internalserver",
        "apiconnection",
        "overloaded",
    )
    return any(m in name for m in transient_markers)


@dataclass
class AttemptInfo:
    provider: str
    model: str
    attempt: int
    latency_ms: float
    outcome: str  # success | transient_error | fatal_error
    error: str | None = None
    answered_model: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    cost_usd: float | None = None


class ModelRouter:
    """Executes an extraction call across the provider chain with bounded retries."""

    def __init__(
        self,
        chain: list[ProviderChoice],
        *,
        max_retries: int | None = None,
        on_attempt: Callable[[AttemptInfo], None] | None = None,
    ) -> None:
        self.chain = chain or [ProviderChoice(settings.llm_provider, default_model_for(settings.llm_provider))]
        self.max_retries = settings.llm_provider_max_retries if max_retries is None else max_retries
        self.on_attempt = on_attempt
        self.answered_by: list[str] = []  # each model that answered a call, in order of first use

    def model_label(self) -> str:
        """The model that answered, or every model if sections were answered by different ones."""
        return " + ".join(self.answered_by) or self.chain[0].label()

    def extract(self, user_content: str, **options) -> str:
        from .registry import call_provider

        last_exc: Exception | None = None
        for choice in self.chain:
            for attempt in range(self.max_retries + 1):
                t0 = time.perf_counter()
                try:
                    done = call_provider(choice.provider, choice.model, user_content, **options)
                    self._emit(choice, attempt, t0, "success", done=done)
                    label = f"{choice.provider}:{done.model}"
                    if label not in self.answered_by:
                        self.answered_by.append(label)
                    return done.text
                except Exception as exc:  # noqa: BLE001
                    last_exc = exc
                    transient = is_transient(exc)
                    self._emit(
                        choice,
                        attempt,
                        t0,
                        "transient_error" if transient else "fatal_error",
                        error=str(exc),
                    )
                    if not transient:
                        break  # advance to next provider in the chain
                    if attempt < self.max_retries:
                        # Exponential backoff with jitter.
                        time.sleep(min(8.0, (2 ** attempt) * 0.5) + random.random() * 0.25)
        raise AllProvidersFailed(
            f"All providers failed ({[c.label() for c in self.chain]}): {last_exc}"
        ) from last_exc

    def _emit(
        self, choice: ProviderChoice, attempt: int, t0: float, outcome: str, error: str | None = None,
        done: Completion | None = None,
    ) -> None:
        if self.on_attempt is None:
            return
        self.on_attempt(
            AttemptInfo(
                provider=choice.provider,
                model=choice.model,
                attempt=attempt,
                latency_ms=(time.perf_counter() - t0) * 1000,
                outcome=outcome,
                error=error,
                answered_model=done.model if done else None,
                input_tokens=done.input_tokens if done and done.billed else None,
                output_tokens=done.output_tokens if done and done.billed else None,
                cost_usd=done.cost if done else None,
            )
        )
