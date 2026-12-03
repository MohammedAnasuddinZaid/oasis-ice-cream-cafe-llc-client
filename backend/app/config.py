"""Typed, validated runtime configuration.

Secrets are held as ``SecretStr`` so they are never printed by accident.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # Application
    app_env: Literal["development", "test", "production"] = "development"
    app_name: str = "Oasis Ice Cream Cafe"
    app_version: str = "0.3.0"
    app_base_url: str = "http://localhost:8000"
    business_timezone: str = "Asia/Dubai"
    log_level: str = "INFO"
    secret_key: SecretStr = SecretStr("dev-only-secret-change-me")
    database_url: str = "sqlite:///./data/app.db"
    auto_create_schema: bool = False
    cors_origins: str = "http://localhost:8000"
    max_request_bytes: int = 262_144

    # WhatsApp
    whatsapp_mode: Literal["mock", "live"] = "mock"
    whatsapp_access_token: SecretStr | None = None
    whatsapp_phone_number_id: str | None = None
    whatsapp_business_account_id: str | None = None
    whatsapp_app_secret: SecretStr | None = None
    whatsapp_verify_token: SecretStr | None = None
    whatsapp_graph_api_version: str = "v27.0"
    whatsapp_default_locale: str = "en_US"
    whatsapp_http_timeout_seconds: float = 15.0
    whatsapp_max_retries: int = 2
    whatsapp_retry_backoff_seconds: float = 1.0
    whatsapp_require_signature: bool = True
    whatsapp_allow_unsigned_test_events: bool = False

    # AI
    ai_provider: Literal["mock", "openai_compatible", "disabled"] = "mock"
    ai_model: str | None = None
    ai_api_key: SecretStr | None = None
    openai_api_key: SecretStr | None = None
    openrouter_api_key: SecretStr | None = None
    gemini_api_key: SecretStr | None = None
    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = "llama3.2"
    ai_base_url: str = "https://openrouter.ai/api/v1"
    ai_max_output_tokens: int = Field(default=400, ge=50, le=4000)
    ai_request_timeout_seconds: float = 15.0
    ai_max_tool_calls: int = Field(default=5, ge=1, le=20)
    ai_daily_budget_limit: float | None = None
    ai_enabled: bool = True

    # Voice-assisted service reporting. Mock works offline; the real provider is
    # used only when explicitly configured with a key.
    transcription_provider: Literal["disabled", "mock", "openai_compatible"] = "mock"
    transcription_model: str = "gpt-4o-transcribe"
    transcription_base_url: str = "https://api.openai.com/v1"
    transcription_api_key: SecretStr | None = None
    transcription_timeout_seconds: float = 30.0
    transcription_max_bytes: int = Field(
        default=8_000_000, ge=100_000, le=25_000_000
    )
    transcription_language: str = "en"

    # Admin
    admin_bootstrap_email: str | None = None
    admin_bootstrap_password: SecretStr | None = None
    admin_session_ttl_hours: int = 12
    admin_login_max_attempts: int = 5
    admin_login_lockout_minutes: int = 15
    admin_upload_max_bytes: int = Field(default=3_000_000, ge=50_000, le=10_000_000)
    media_root: str = "./data/uploads"

    # Deployment
    sentry_dsn: SecretStr | None = None
    public_webhook_url: str | None = None
    redis_url: str | None = None

    @model_validator(mode="after")
    def validate_mode(self) -> Settings:
        if self.app_env == "production":
            if self.auto_create_schema:
                raise ValueError(
                    "AUTO_CREATE_SCHEMA must be false in production; use Alembic migrations"
                )
            if self.secret_key.get_secret_value().startswith("dev-only"):
                raise ValueError("SECRET_KEY must be a strong random value in production")
            if self.whatsapp_allow_unsigned_test_events:
                raise ValueError("Unsigned test events are forbidden in production")
            if self.cors_origins.strip() in {"", "*"}:
                raise ValueError("CORS_ORIGINS must list explicit origins in production")
        if self.whatsapp_mode == "live":
            for name, value in (
                ("WHATSAPP_ACCESS_TOKEN", self.whatsapp_access_token),
                ("WHATSAPP_APP_SECRET", self.whatsapp_app_secret),
                ("WHATSAPP_VERIFY_TOKEN", self.whatsapp_verify_token),
            ):
                if not value or not value.get_secret_value():
                    raise ValueError(f"{name} is required in live mode")
            if not self.whatsapp_phone_number_id:
                raise ValueError("WHATSAPP_PHONE_NUMBER_ID is required in live mode")
            if not self.whatsapp_require_signature:
                raise ValueError("Webhook signature verification cannot be disabled in live mode")
        if self.ai_provider == "openai_compatible":
            key = (
                self.ai_api_key
                or self.openrouter_api_key
                or self.openai_api_key
                or self.gemini_api_key
            )
            if not key or not key.get_secret_value():
                raise ValueError(
                    "An AI key is required when AI_PROVIDER=openai_compatible "
                    "(AI_API_KEY, OPENROUTER_API_KEY, OPENAI_API_KEY or GEMINI_API_KEY)"
                )
        if self.transcription_provider == "openai_compatible":
            if not self.transcription_api_key or not self.transcription_api_key.get_secret_value():
                raise ValueError(
                    "TRANSCRIPTION_API_KEY is required when "
                    "TRANSCRIPTION_PROVIDER=openai_compatible"
                )
        return self

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"

    @property
    def is_live_whatsapp(self) -> bool:
        return self.whatsapp_mode == "live"

    @property
    def ai_api_key_value(self) -> str | None:
        key = (
            self.ai_api_key or self.openrouter_api_key or self.openai_api_key or self.gemini_api_key
        )
        return key.get_secret_value() if key else None

    @property
    def transcription_api_key_value(self) -> str | None:
        key = self.transcription_api_key or self.openai_api_key
        return key.get_secret_value() if key else None

    @property
    def resolved_ai_base_url(self) -> str:
        if self.ai_base_url and self.ai_base_url != "https://openrouter.ai/api/v1":
            return self.ai_base_url
        if self.gemini_api_key and not (
            self.ai_api_key or self.openrouter_api_key or self.openai_api_key
        ):
            return "https://generativelanguage.googleapis.com/v1beta/openai/"
        if self.openai_api_key and not (self.ai_api_key or self.openrouter_api_key):
            return "https://api.openai.com/v1"
        return self.ai_base_url

    @property
    def cors_origin_list(self) -> list[str]:
        return [item.strip() for item in self.cors_origins.split(",") if item.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
