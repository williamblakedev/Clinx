from __future__ import annotations

import logging

from ...config import get_settings
from ..prompts.templates import SYSTEM_PROMPT
from .completion import Completion

settings = get_settings()
logger = logging.getLogger("clinx.llm.anthropic")

# Models that accept output_config.effort and the larger non-streaming max_tokens. Any other model (e.g. an
# older one set as a per-org or per-document override) gets the original request shape: 4096, no effort.
_EFFORT_MODELS = (
    "claude-opus-4-6", "claude-opus-4-7", "claude-opus-4-8", "claude-opus-5", "claude-sonnet-4-6",
    "claude-sonnet-5", "claude-haiku-5", "claude-fable-5", "claude-mythos-5",
)
# Models that support the server-side refusal fallback (beta): a declined request is re-run on a fallback
# model inside the same call instead of coming back empty.
FALLBACK_MODELS = ("claude-opus-5-5", "claude-sonnet-5-5", "claude-fable-5-2", "claude-fable-5-1")


def _billed(resp, requested: str) -> tuple[str, list[tuple[str, int, int]]]:
    """(model that answered, billed attempts). After a server-side fallback, `usage` covers only the model that
    answered; `usage.iterations` also lists the attempts that declined, which are billed too."""
    answered = getattr(resp, "model", None) or requested
    usage = resp.usage
    attempts = [
        (getattr(i, "model", None) or answered, i.input_tokens, i.output_tokens)
        for i in getattr(usage, "iterations", None) or []
        if getattr(i, "type", "") in ("message", "fallback_message")
    ]
    return answered, attempts or [(answered, usage.input_tokens, usage.output_tokens)]


def call_anthropic(
    user_content: str, model: str | None = None, *, system: str = SYSTEM_PROMPT, schema: dict | None = None,
) -> Completion:
    from anthropic import Anthropic

    model = model or settings.anthropic_model
    # ModelRouter retries. If the SDK did too, attempts that may be billed would go unrecorded.
    client = Anthropic(api_key=settings.anthropic_api_key.strip(), max_retries=0, timeout=settings.llm_timeout_seconds)
    params: dict = dict(model=model, system=system, messages=[{"role": "user", "content": user_content}])
    if model.startswith(_EFFORT_MODELS):
        params["max_tokens"] = 16000  # thinking tokens count toward this on models that think by default
        params["output_config"] = {"effort": settings.anthropic_effort}
    else:
        params["max_tokens"] = 4096
    if schema is not None:
        params["output_config"] = {**params.get("output_config", {}), "format": {"type": "json_schema", "schema": schema}}
    if model.startswith(FALLBACK_MODELS):
        resp = client.beta.messages.create(**params, betas=["server-side-fallback-2026-07-01"], fallbacks="default")
    else:
        resp = client.messages.create(**params)

    answered, billed = _billed(resp, model)
    if resp.stop_reason in ("max_tokens", "refusal", "model_context_window_exceeded"):
        # Never hand back partial JSON. An empty reply fails parsing in llm._extract_section, which retries
        # and then degrades this one section to empty, so the rest of the document still reaches review.
        logger.warning("%s stopped with stop_reason=%s; treating the section as unparseable", model, resp.stop_reason)
        return Completion("", answered, billed)
    text = "".join(block.text for block in resp.content if getattr(block, "type", "") == "text")
    return Completion(text, answered, billed)
