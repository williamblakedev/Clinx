from __future__ import annotations

from openai import OpenAI

from ...config import get_settings
from ..prompts.templates import SYSTEM_PROMPT
from .completion import Completion

settings = get_settings()


def call_openai(
    user_content: str, model: str | None = None, *, system: str = SYSTEM_PROMPT, schema: dict | None = None,
) -> Completion:
    client = OpenAI(api_key=settings.openai_api_key, max_retries=0)  # ModelRouter retries
    resp = client.chat.completions.create(
        model=model or settings.openai_model,
        messages=[
            {"role": "system", "content": system},
            {"role": "user", "content": user_content},
        ],
        temperature=0,
        response_format={"type": "json_object"} if schema is None else {
            "type": "json_schema", "json_schema": {"name": "answer", "strict": True, "schema": schema}},
    )
    answered = resp.model or model or settings.openai_model
    usage = resp.usage
    billed = [(answered, usage.prompt_tokens, usage.completion_tokens)] if usage else []
    return Completion(resp.choices[0].message.content or "{}", answered, billed)
