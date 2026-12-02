"""FastAPI application entrypoint."""

from __future__ import annotations

import logging
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from backend.app import __version__
from backend.app.api import admin, driver, health, media, mock, pages, webhooks
from backend.app.config import get_settings
from backend.app.db.session import init_schema
from backend.app.errors import AppError
from backend.app.observability.logging import configure_logging, request_id_var

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    settings = get_settings()
    configure_logging(settings.log_level)
    if settings.auto_create_schema:
        init_schema(settings)
    logger.info(
        "app_started",
        extra={
            "extra_fields": {
                "env": settings.app_env,
                "whatsapp_mode": settings.whatsapp_mode,
                "ai_provider": settings.ai_provider,
                "mock_mode": settings.whatsapp_mode == "mock",
            }
        },
    )
    yield
    logger.info("app_stopped")


app = FastAPI(
    title="Oasis Ice Cream Cafe — WhatsApp Van Booking",
    version=__version__,
    description=(
        "WhatsApp ice-cream-van booking assistant with admin dispatch and a driver "
        "accept/reject portal. Mock mode requires no external credentials."
    ),
    lifespan=lifespan,
)

settings = get_settings()
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "X-CSRF-Token"],
)


@app.middleware("http")
async def request_context(request: Request, call_next):
    token = request_id_var.set(request.headers.get("X-Request-ID") or uuid.uuid4().hex[:16])
    try:
        response = await call_next(request)
        response.headers["X-Request-ID"] = request_id_var.get()
        return response
    finally:
        request_id_var.reset(token)


@app.exception_handler(AppError)
async def app_error_handler(_request: Request, exc: AppError) -> JSONResponse:
    logger.warning("app_error", extra={"extra_fields": {"code": exc.code}})
    return JSONResponse(status_code=exc.http_status, content=exc.public_dict())


@app.exception_handler(Exception)
async def unhandled_error_handler(_request: Request, exc: Exception) -> JSONResponse:
    logger.exception("unhandled_error", extra={"extra_fields": {"type": type(exc).__name__}})
    return JSONResponse(
        status_code=500,
        content={"error": {"code": "INTERNAL_ERROR", "message": "Unexpected server error"}},
    )


app.include_router(health.router)
app.include_router(webhooks.router)
app.include_router(mock.router)
app.include_router(admin.router)
app.include_router(driver.router)
app.include_router(media.router)
app.include_router(pages.router)
