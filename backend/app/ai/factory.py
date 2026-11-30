"""Build the configured AI provider without leaking keys into business code."""

from __future__ import annotations

from backend.app.ai.provider import AIProvider
from backend.app.config import Settings


def build_ai_provider(settings: Settings) -> AIProvider:
    if settings.ai_provider == "openai_compatible" and settings.ai_enabled:
        from backend.app.ai.providers.openai_compatible import OpenAICompatibleProvider

        return OpenAICompatibleProvider(
            base_url=settings.resolved_ai_base_url,
            api_key=settings.ai_api_key_value,
            model=settings.ai_model or "openai/gpt-4o-mini",
        )
    from backend.app.ai.providers.mock import OfflineProvider

    return OfflineProvider()
