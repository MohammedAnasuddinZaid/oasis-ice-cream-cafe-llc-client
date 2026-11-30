"""Provider-agnostic AI decision types and interface."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from pydantic import BaseModel, Field


class AgentDecision(BaseModel):
    tool: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    confidence: float = 0.8
    source: str = "rules"
    usage: dict[str, Any] = Field(default_factory=dict)


class AIProvider(ABC):
    name: str = "base"

    @abstractmethod
    def generate_decision(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        tools: list[dict[str, Any]],
        model: str | None,
        timeout_seconds: float,
        max_output_tokens: int,
    ) -> AgentDecision: ...

    def close(self) -> None:
        """Optional cleanup hook; providers with an HTTP client override this."""
        return None
