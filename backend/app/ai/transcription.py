"""Pluggable speech-to-text for driver service reports.

Transcription is deliberately separate from structured-field extraction: the
provider returns raw text, and the deterministic parser (see
``backend.app.bookings.report_parsing``) proposes quantity/unit fields that the
driver must review and confirm. Voice input can never finalise a report.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

import httpx

from backend.app.config import Settings
from backend.app.errors import ConfigurationError, ProviderError

logger = logging.getLogger(__name__)

ALLOWED_AUDIO_TYPES = {
    "audio/webm": "webm",
    "audio/ogg": "ogg",
    "audio/wav": "wav",
    "audio/x-wav": "wav",
    "audio/mpeg": "mp3",
    "audio/mp4": "mp4",
    "audio/m4a": "m4a",
}


@dataclass(frozen=True)
class Transcript:
    text: str
    provider: str
    simulated: bool
    language: str = ""


class Transcriber(Protocol):
    def transcribe(
        self,
        audio: bytes,
        *,
        filename: str,
        content_type: str,
        language: str | None = None,
        hint: str | None = None,
    ) -> Transcript: ...


class MockTranscriber:
    """Offline transcriber used by tests and local development.

    Real speech recognition is not simulated. The caller may supply an explicit
    ``hint`` (the transcript the operator typed or a test fixture). Without one
    the provider returns an empty transcript so the UI asks for manual entry
    instead of inventing words.
    """

    def transcribe(
        self,
        audio: bytes,
        *,
        filename: str,
        content_type: str,
        language: str | None = None,
        hint: str | None = None,
    ) -> Transcript:
        text = (hint or "").strip()
        return Transcript(text=text, provider="mock", simulated=True, language=language or "")


class OpenAICompatibleTranscriber:
    def __init__(self, settings: Settings) -> None:
        key = settings.transcription_api_key_value
        if not key:
            raise ConfigurationError("Transcription API key is not configured")
        self._settings = settings
        self._key = key

    def transcribe(
        self,
        audio: bytes,
        *,
        filename: str,
        content_type: str,
        language: str | None = None,
        hint: str | None = None,
    ) -> Transcript:
        settings = self._settings
        url = settings.transcription_base_url.rstrip("/") + "/audio/transcriptions"
        data: dict[str, str] = {"model": settings.transcription_model}
        if language:
            data["language"] = language
        files = {
            "file": (
                filename or "report.webm",
                audio,
                content_type or "application/octet-stream",
            )
        }
        try:
            response = httpx.post(
                url,
                headers={"Authorization": f"Bearer {self._key}"},
                data=data,
                files=files,
                timeout=settings.transcription_timeout_seconds,
            )
        except httpx.HTTPError as exc:  # network failure, timeout
            raise ProviderError("Transcription service is unavailable") from exc
        if response.status_code >= 400:
            # Never log audio or credentials; status only.
            logger.warning("transcription_failed status=%s", response.status_code)
            raise ProviderError("Transcription service rejected the audio")
        try:
            payload = response.json()
        except ValueError as exc:
            raise ProviderError("Transcription service returned an invalid response") from exc
        text = str(payload.get("text") or "").strip()
        return Transcript(text=text, provider="openai_compatible", simulated=False, language=language or "")


def build_transcriber(settings: Settings) -> Transcriber | None:
    if settings.transcription_provider == "disabled":
        return None
    if settings.transcription_provider == "mock":
        return MockTranscriber()
    if settings.transcription_provider == "openai_compatible":
        return OpenAICompatibleTranscriber(settings)
    return None