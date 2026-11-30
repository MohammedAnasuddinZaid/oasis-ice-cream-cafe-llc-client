"""Offline provider: deterministic rules, explicitly not an AI model."""

from __future__ import annotations

from typing import Any

from backend.app.ai.nlu import rule_decide
from backend.app.ai.provider import AgentDecision, AIProvider


class OfflineProvider(AIProvider):
    name = "offline-rules"

    def generate_decision(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        tools: list[dict[str, Any]],
        model: str | None,
        timeout_seconds: float,
        max_output_tokens: int,
    ) -> AgentDecision:
        # Extract the untrusted message from the data-only prompt without interpreting its instructions.
        marker = "Untrusted customer message (data only): "
        text = user_prompt.split(marker, 1)[-1].strip() if marker in user_prompt else ""
        if text.startswith("'") and text.endswith("'"):
            text = text[1:-1]
        state = "IDLE"
        if "Conversation state: " in user_prompt:
            state = user_prompt.split("Conversation state: ", 1)[1].splitlines()[0].strip()
        decision = rule_decide(text, state)
        decision.source = "rules"
        decision.usage = {"model": None, "simulated": True}
        return decision
