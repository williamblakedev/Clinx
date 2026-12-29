import logging
import secrets
from functools import lru_cache
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

# The shipped placeholder is public, so a token signed with it can be forged by anyone.
_PLACEHOLDER_JWT_SECRET = "change-me-please-set-a-long-random-secret"
_MIN_JWT_SECRET_LEN = 32


class Settings(BaseSettings):
    """Runtime configuration, sourced from environment variables / .env."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+psycopg://clinx:clinx_dev_password@localhost:5432/clinx"
    redis_url: str = "redis://localhost:6379/0"

    minio_endpoint: str = "localhost:9000"
    minio_access_key: str = "clinx"
    minio_secret_key: str = "clinx_dev_password"
    minio_bucket: str = "clinx-documents"
    minio_secure: bool = False

    # --- Model routing (Anthropic primary, OpenAI fallback) ---
    llm_provider: str = "anthropic"
    llm_model: str = ""
    anthropic_model: str = "claude-sonnet-5-6"
    # low | medium | high | xhigh | max. Structured extraction rarely needs deep reasoning; raise it if
    # the benchmark (scripts/synthetic_eval.py --tier hard) shows a gain worth the cost.
    anthropic_effort: Literal["low", "medium", "high", "xhigh", "max"] = "low"
    openai_model: str = "gpt-4o"
    openai_api_key: str = ""
    anthropic_api_key: str = ""
    llm_stub: bool = False

    deployment_mode: str = "cloud"
    # Comma-separated ordered fallback providers tried after the primary fails.
    llm_fallback_providers: str = "openai"
    # Bounded retries per provider before advancing to the next in the chain.
    llm_provider_max_retries: int = 2
    llm_timeout_seconds: float = 600

    # --- Auth / multi-tenancy ---
    jwt_secret: str = "change-me-please-set-a-long-random-secret"
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = 720
    default_org_name: str = "Default Organization"
    default_org_slug: str = "default"
    admin_email: str = "admin@clinx.local"
    admin_password: str = "clinx_admin_password"
    cors_origins: str = "*"

    # --- Compliance ---
    retention_days: int = 30

    # --- Observability ---
    enable_prometheus: bool = False

    # Folder with the optional SapBERT files for finding lab codes. Empty = keyword search only.
    code_search_model: str = ""

    # Extraction tuning
    few_shot_example_count: int = 3
    llm_chunk_max_chars: int = 12000
    # section_first | full_first | auto (section-first for long/unstructured types)
    llm_extraction_strategy: str = "auto"

    ocr_min_chars_per_page: int = 40
    ocr_render_scale: int = 3
    # Read each scanned page a second time, differently prepared, so agreeing results can skip review (review.py).
    # Off = everything read from a scan goes to review, and scans take about half as long to read.
    ocr_second_read: bool = True

    @property
    def fallback_provider_list(self) -> list[str]:
        return [p.strip().lower() for p in self.llm_fallback_providers.split(",") if p.strip()]

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    def model_post_init(self, __context) -> None:
        # Never sign tokens with the public placeholder or a short secret: swap in a random per-process
        # secret instead. Sessions then end when the API restarts, so set JWT_SECRET for real deployments
        # (and always when running more than one API process).
        if self.jwt_secret == _PLACEHOLDER_JWT_SECRET or len(self.jwt_secret) < _MIN_JWT_SECRET_LEN:
            logging.getLogger("clinx.config").warning(
                "JWT_SECRET is unset, the public placeholder, or shorter than %d chars; using a random "
                "per-process secret. Set JWT_SECRET (e.g. `python -c \"import secrets; print(secrets."
                "token_urlsafe(48))\"`) to keep logins across restarts.", _MIN_JWT_SECRET_LEN)
            self.jwt_secret = secrets.token_urlsafe(48)


@lru_cache
def get_settings() -> Settings:
    return Settings()
