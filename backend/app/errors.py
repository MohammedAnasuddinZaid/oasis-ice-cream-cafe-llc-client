"""Application exceptions with explicit, stable error codes."""

from __future__ import annotations


class AppError(Exception):
    code = "INTERNAL_ERROR"
    http_status = 500

    def __init__(self, message: str, *, details: dict | None = None) -> None:
        self.message = message
        self.details = details or {}
        super().__init__(message)

    def public_dict(self) -> dict:
        return {"error": {"code": self.code, "message": self.message}}


class ConfigurationError(AppError):
    code = "CONFIGURATION_ERROR"
    http_status = 500


class InvalidInput(AppError):
    code = "INVALID_INPUT"
    http_status = 400


class WebhookSignatureError(AppError):
    code = "INVALID_SIGNATURE"
    http_status = 401


class InvalidWebhookPayload(AppError):
    code = "INVALID_WEBHOOK"
    http_status = 400


class DuplicateEvent(AppError):
    code = "DUPLICATE_EVENT"
    http_status = 202


class NotFound(AppError):
    code = "NOT_FOUND"
    http_status = 404


class Unauthorized(AppError):
    code = "UNAUTHORIZED"
    http_status = 401


class Forbidden(AppError):
    code = "FORBIDDEN"
    http_status = 403


class InvalidStateTransition(AppError):
    code = "INVALID_STATE"
    http_status = 409


class CartError(AppError):
    code = "CART_ERROR"
    http_status = 409


class DeliveryError(AppError):
    code = "DELIVERY_ERROR"
    http_status = 422


class OrderError(AppError):
    code = "ORDER_ERROR"
    http_status = 409


class AIServiceError(AppError):
    code = "AI_ERROR"
    http_status = 502


class ProviderError(AppError):
    code = "WHATSAPP_ERROR"
    http_status = 502

    def __init__(
        self, message: str, *, retryable: bool = False, status_code: int | None = None
    ) -> None:
        super().__init__(message)
        self.retryable = retryable
        self.status_code = status_code
