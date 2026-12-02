"""Minimal server-rendered admin dashboard (no frontend build step)."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from backend.app.config import Settings, get_settings

router = APIRouter(tags=["dashboard"])
_templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))


@router.get("/admin", response_class=HTMLResponse)
def admin_page(request: Request, settings: Settings = Depends(get_settings)):
    return _templates.TemplateResponse(
        request,
        "admin.html",
        {"app_name": settings.app_name, "is_production": settings.is_production},
    )


@router.get("/chat", response_class=HTMLResponse)
def chat_page(request: Request):
    return _templates.TemplateResponse(request, "chat.html", {})


@router.get("/driver", response_class=HTMLResponse)
def driver_page(request: Request, settings: Settings = Depends(get_settings)):
    return _templates.TemplateResponse(
        request,
        "driver.html",
        {"app_name": settings.app_name, "is_production": settings.is_production},
    )


@router.get("/", response_class=HTMLResponse)
def home(request: Request):
    return HTMLResponse(
        "<!doctype html><meta charset='utf-8'><title>Oasis Ice Cream Cafe</title>"
        "<body style='font-family:system-ui;padding:2rem'>"
        "<h1>Oasis Ice Cream Cafe LLC — Van Booking</h1>"
        "<p>Book our ice-cream van for your celebration over WhatsApp.</p>"
        "<p>Operational endpoints: <a href='/health/live'>/health/live</a>, "
        "<a href='/health/ready'>/health/ready</a>, <a href='/docs'>/docs</a>.</p>"
        "<p>Dispatch dashboard: <a href='/admin'>/admin</a></p>"
        "<p>Driver portal: <a href='/driver'>/driver</a></p>"
        "<p>Local chat (simulated WhatsApp): <a href='/chat'>/chat</a></p>"
        "<p>Customer conversations happen in WhatsApp. Local simulation: "
        "<code>POST /api/mock/inbound</code>.</p>"
        "</body>"
    )
