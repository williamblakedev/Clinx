from __future__ import annotations

from .completion import Completion


def call_provider(provider: str, model: str, user_content: str, **options) -> Completion:
    """Dispatch a single extraction call to a concrete provider.

    Retries and fallback across providers are handled by the ModelRouter; this
    function performs exactly one attempt against one provider. ``options`` are ``system`` and ``schema``.
    """
    provider = provider.lower()

    if provider == "anthropic":
        from .anthropic_provider import call_anthropic

        return call_anthropic(user_content, model, **options)

    if provider == "openai":
        from .openai_provider import call_openai

        return call_openai(user_content, model, **options)

    raise ValueError(f"Unsupported LLM provider: {provider!r} (use anthropic or openai)")
