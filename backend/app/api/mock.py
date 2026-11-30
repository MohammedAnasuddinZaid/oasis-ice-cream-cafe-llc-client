"""Local simulation API: clearly labelled simulated WhatsApp events."""

from __future__ import annotations

from uuid import uuid4

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.config import Settings, get_settings
from backend.app.db.session import get_db
from backend.app.whatsapp.processor import process_webhook
from backend.app.whatsapp.schemas import InboundMessage, ParsedWebhook

router = APIRouter(prefix="/api/mock", tags=["mock"])


class SimulatedInbound(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    sender: str = Field(default="demo-customer", max_length=128)
    display_name: str | None = Field(default=None, max_length=150)
    interactive_id: str | None = Field(default=None, max_length=120)


@router.post("/inbound")
def simulate_inbound(
    payload: SimulatedInbound,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict:
    from backend.app.db.models.platform import OutboundMessage

    inbound = InboundMessage(
        provider_message_id=f"mock-{uuid4().hex}",
        wa_id=payload.sender,
        bsuid=None,
        display_name=payload.display_name,
        phone_number=payload.sender,
        text=payload.message,
        message_type="interactive" if payload.interactive_id else "text",
        timestamp="0",
        interactive_id=payload.interactive_id,
    )
    result = process_webhook(db, ParsedWebhook(messages=(inbound,)), settings=settings)
    records = list(
        db.scalars(
            select(OutboundMessage)
            .where(OutboundMessage.recipient == payload.sender)
            .order_by(OutboundMessage.created_at.desc())
            .limit(20)
        ).all()
    )
    return {
        "simulated": True,
        "result": result.__dict__,
        "replies": [
            {"text": r.text_preview, "simulated": r.simulated, "status": r.status}
            for r in reversed(records)
        ],
    }
