"""Controlled AI orchestration: bounded decisions, validated tools, safe fallback."""

from __future__ import annotations

import logging
from typing import Any

from backend.app.ai.nlu import rule_decide
from backend.app.ai.prompts import SYSTEM_PROMPT, user_prompt
from backend.app.ai.provider import AgentDecision, AIProvider
from backend.app.ai.tools.registry import TOOLS, validate_arguments
from backend.app.config import Settings
from backend.app.errors import AIServiceError, InvalidInput

logger = logging.getLogger(__name__)


class AgentOrchestrator:
    def __init__(
        self, settings: Settings, provider: AIProvider, *, business_ai_enabled: bool = True
    ) -> None:
        self.settings = settings
        self.provider = provider
        self.business_ai_enabled = business_ai_enabled

    def decide(
        self,
        text: str,
        state: str,
        product_names: list[str] | None = None,
        *,
        context: dict[str, Any] | None = None,
        knowledge: str = "",
    ) -> AgentDecision:
        fallback = rule_decide(text, state, product_names, context=context)
        if (
            not self.settings.ai_enabled
            or not self.business_ai_enabled
            or self.settings.ai_provider != "openai_compatible"
        ):
            return fallback
        allowed = sorted(TOOLS)
        try:
            decision = self.provider.generate_decision(
                system_prompt=SYSTEM_PROMPT,
                user_prompt=user_prompt(text, state, allowed, context=context, knowledge=knowledge),
                tools=[TOOLS[name].schema() for name in allowed],
                model=self.settings.ai_model,
                timeout_seconds=self.settings.ai_request_timeout_seconds,
                max_output_tokens=self.settings.ai_max_output_tokens,
            )
            if decision.tool not in TOOLS:
                raise InvalidInput("Model requested an unavailable tool")
            validate_arguments(decision.tool, decision.arguments)
            return decision
        except (AIServiceError, InvalidInput, ValueError) as exc:
            logger.warning(
                "ai_fallback",
                extra={
                    "extra_fields": {
                        "reason": exc.message if hasattr(exc, "message") else "invalid output"
                    }
                },
            )
            fallback.source = "rules-fallback"
            return fallback

    def validate(self, decision: AgentDecision, state: str):
        """Authorization gate: only allowed tools in the current conversation state."""
        if decision.tool not in TOOLS:
            raise InvalidInput("That operation is not available")
        tool = TOOLS[decision.tool]
        if tool.allowed_states is not None and state not in tool.allowed_states:
            raise InvalidInput("That operation is not available in this step of the conversation")
        args = validate_arguments(decision.tool, decision.arguments)
        return tool, args
