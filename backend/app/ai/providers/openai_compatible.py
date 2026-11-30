"""OpenAI-compatible Chat Completions provider (OpenRouter, OpenAI, Gemini OpenAI shim, Ollama)."""

from __future__ import annotations

import json
from typing import Any

import httpx

from backend.app.ai.provider import AgentDecision, AIProvider
from backend.app.errors import AIServiceError


class OpenAICompatibleProvider(AIProvider):
    name = "openai-compatible"

    def __init__(self, *, base_url: str, api_key: str | None, model: str) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        self._client = httpx.Client(headers=headers)

    def close(self) -> None:
        self._client.close()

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
        payload: dict[str, Any] = {
            "model": model or self.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": 0,
            "max_tokens": max_output_tokens,
            "tools": [{"type": "function", "function": tool} for tool in tools],
            "tool_choice": "auto",
        }
        try:
            response = self._client.post(
                f"{self.base_url}/chat/completions", json=payload, timeout=timeout_seconds
            )
        except httpx.TimeoutException as exc:
            raise AIServiceError("AI provider timed out") from exc
        except httpx.RequestError as exc:
            raise AIServiceError("AI provider is unreachable") from exc
        if response.status_code >= 400:
            raise AIServiceError(f"AI provider rejected the request (HTTP {response.status_code})")
        try:
            data = response.json()
            message = data["choices"][0]["message"]
            calls = message.get("tool_calls") or []
            if calls:
                function = calls[0]["function"]
                parsed = json.loads(function["arguments"] or "{}")
                tool_name = function["name"]
            else:
                parsed = json.loads(message.get("content") or "{}")
                tool_name = str(parsed.get("tool", ""))
            arguments = parsed.get("arguments", {}) if tool_name else {}
            usage = data.get("usage", {})
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise AIServiceError("AI provider returned an unexpected response") from exc
        if not tool_name or not isinstance(arguments, dict):
            raise AIServiceError("AI provider did not return a valid tool call")
        return AgentDecision(
            tool=str(tool_name),
            arguments=arguments,
            confidence=1.0,
            source="model",
            usage={
                "prompt_tokens": usage.get("prompt_tokens"),
                "completion_tokens": usage.get("completion_tokens"),
                "model": model or self.model,
            },
        )
