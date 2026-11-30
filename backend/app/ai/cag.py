"""Cache-Augmented Generation: preload stable shop knowledge for fast grounding.

The cache holds a deterministic snapshot of catalog, FAQs, policies, and settings.
It is invalidated on admin mutations and can be refreshed explicitly.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.catalog.service import format_money, get_business, get_business_settings, list_products, list_variants
from backend.app.db.models.customer import FAQ, BuzzwordAlias, KnowledgeArticle


@dataclass
class ShopSnapshot:
    version: int
    business_id: str
    business_name: str
    currency: str
    catalog_text: str
    faqs_text: str
    policies_text: str
    settings_text: str
    persona_text: str = ""
    knowledge_text: str = ""
    buzzwords_text: str = ""
    product_index: list[dict[str, Any]] = field(default_factory=list)
    faq_index: list[dict[str, Any]] = field(default_factory=list)
    knowledge_index: list[dict[str, Any]] = field(default_factory=list)
    buzzword_index: list[dict[str, Any]] = field(default_factory=list)
    built_at: float = 0.0


class ShopKnowledgeCache:
    """Process-local cache with a database-backed version for multi-worker safety.

    The business row carries ``knowledge_version``. Every admin mutation increments it
    in the same transaction, so a worker cannot keep serving stale knowledge even when
    another process handled the edit. The TTL is a final safety net for direct DB edits
    made outside the admin API (for example during an incident).
    """

    def __init__(self, *, ttl_seconds: float = 300.0, max_snapshots: int = 64) -> None:
        self._lock = threading.RLock()
        self._version = 0
        self._snapshots: dict[str, ShopSnapshot] = {}
        self._ttl_seconds = ttl_seconds
        self._max_snapshots = max_snapshots

    @property
    def version(self) -> int:
        with self._lock:
            return self._version

    def invalidate(self, business_id: str | None = None) -> None:
        with self._lock:
            self._version += 1
            if business_id is None:
                self._snapshots.clear()
            else:
                self._snapshots.pop(business_id, None)

    def get(self, db: Session, business_id: str | None = None) -> ShopSnapshot:
        business = get_business(db, business_id)
        assert business is not None
        db_version = int(getattr(business, "knowledge_version", 0) or 0)
        now = time.monotonic()
        with self._lock:
            snap = self._snapshots.get(business.id)
            if (
                snap is not None
                and snap.version == db_version
                and (now - snap.built_at) < self._ttl_seconds
            ):
                return snap
        snap = self._build(db, business.id, db_version)
        snap.built_at = time.monotonic()
        with self._lock:
            if len(self._snapshots) >= self._max_snapshots and business.id not in self._snapshots:
                self._snapshots.clear()
            self._snapshots[business.id] = snap
            return snap

    def refresh(self, db: Session, business_id: str | None = None) -> ShopSnapshot:
        self.invalidate(business_id)
        return self.get(db, business_id)

    def _build(self, db: Session, business_id: str, version: int) -> ShopSnapshot:
        business = get_business(db, business_id)
        assert business is not None
        setting = get_business_settings(db, business.id)
        products = list_products(db, business.id, active_only=False, limit=200)

        product_index: list[dict[str, Any]] = []
        catalog_lines: list[str] = [f"Catalog for {business.name}:"]
        for p in products:
            variants = list_variants(db, p.id, business.id, active_only=False)
            variant_lines = []
            for v in variants:
                status = "available" if (p.active and v.active) else "unavailable"
                variant_lines.append(
                    f"  - {v.name} ({v.size_label}) {format_money(v.price_minor, setting.currency)} "
                    f"[variant_id={v.id}] [{status}]"
                )
                product_index.append(
                    {
                        "product_id": p.id,
                        "product_name": p.name,
                        "variant_id": v.id,
                        "variant_name": v.name,
                        "size_label": v.size_label,
                        "price_minor": v.price_minor,
                        "currency": setting.currency,
                        "active": bool(p.active and v.active),
                        "image_url": p.image_url,
                        "stock_quantity": v.stock_quantity,
                        "track_stock": bool(v.track_stock),
                        "description": p.description or "",
                        "category": p.category or "",
                        "ingredients": p.ingredients or "",
                        "allergens": p.allergens or "",
                        "dietary": p.dietary or "",
                        "search_text": " ".join(
                            [
                                p.name,
                                p.description or "",
                                p.category or "",
                                v.name,
                                v.size_label,
                                p.ingredients or "",
                                p.allergens or "",
                                p.dietary or "",
                            ]
                        ).lower(),
                    }
                )
            status = "active" if p.active else "inactive"
            catalog_lines.append(f"- {p.name} [{status}]: {p.description or ''}".rstrip())
            catalog_lines.extend(variant_lines or ["  - No variants configured"])

        faqs = list(
            db.scalars(select(FAQ).where(FAQ.business_id == business.id).order_by(FAQ.question)).all()
        )
        faq_index = []
        faq_lines = ["FAQs:"]
        for f in faqs:
            status = "active" if f.active else "inactive"
            faq_lines.append(f"- Q: {f.question} [{status}]")
            faq_lines.append(f"  A: {f.answer}")
            faq_index.append(
                {
                    "id": f.id,
                    "question": f.question,
                    "answer": f.answer,
                    "keywords": f.keywords or "",
                    "active": bool(f.active),
                    "search_text": f"{f.question} {f.keywords or ''} {f.answer}".lower(),
                }
            )
        if len(faq_lines) == 1:
            faq_lines.append("- No FAQs configured.")

        knowledge_rows = list(
            db.scalars(
                select(KnowledgeArticle)
                .where(KnowledgeArticle.business_id == business.id)
                .order_by(KnowledgeArticle.title)
            ).all()
        )
        knowledge_index = []
        knowledge_lines = ["Knowledge articles:"]
        for k in knowledge_rows:
            status = "active" if k.active else "inactive"
            knowledge_lines.append(f"- {k.title} [{k.category}] [{status}]")
            knowledge_lines.append(f"  {k.content}")
            knowledge_index.append(
                {
                    "id": k.id,
                    "title": k.title,
                    "category": k.category,
                    "content": k.content,
                    "keywords": k.keywords or "",
                    "active": bool(k.active),
                    "search_text": f"{k.title} {k.category} {k.keywords or ''} {k.content}".lower(),
                }
            )
        if len(knowledge_lines) == 1:
            knowledge_lines.append("- No knowledge articles configured.")

        buzz_rows = list(
            db.scalars(
                select(BuzzwordAlias)
                .where(BuzzwordAlias.business_id == business.id)
                .order_by(BuzzwordAlias.trigger_phrase)
            ).all()
        )
        buzzword_index = []
        buzz_lines = ["Buzzwords / aliases:"]
        for b in buzz_rows:
            status = "active" if b.active else "inactive"
            buzz_lines.append(
                f"- '{b.trigger_phrase}' -> '{b.canonical_term}' ({b.target_type}) [{status}]"
            )
            buzzword_index.append(
                {
                    "id": b.id,
                    "trigger_phrase": b.trigger_phrase,
                    "canonical_term": b.canonical_term,
                    "target_type": b.target_type,
                    "target_id": b.target_id,
                    "notes": b.notes or "",
                    "active": bool(b.active),
                }
            )
        if len(buzz_lines) == 1:
            buzz_lines.append("- No buzzwords configured.")

        zones = ", ".join(
            str(z.get("name")) for z in (setting.delivery_zones or []) if z.get("enabled", True)
        ) or "None configured"
        policies_lines = [
            "Policies and operations:",
            f"- Ordering methods: {', '.join(setting.ordering_methods or []) or 'Not configured'}",
            f"- Pickup enabled: {'yes' if setting.pickup_enabled else 'no'}",
            f"- Delivery zones: {zones}",
            f"- Minimum order: {format_money(int(setting.minimum_order_minor or 0), setting.currency)}",
            "- Free delivery threshold: "
            f"{format_money(int(setting.free_delivery_threshold_minor or 0), setting.currency)}",
            f"- Payment methods: {', '.join(setting.payment_methods or []) or 'Not configured'}",
            f"- Cancellation: {setting.cancellation_policy or 'Not configured'}",
            f"- Refund: {setting.refund_policy or 'Not configured'}",
            f"- Support: {setting.support_instructions or 'Not configured'}",
            f"- Privacy: {setting.privacy_notice or 'Not configured'}",
            f"- Announcements: {setting.announcements or 'None'}",
            f"- Accepting new orders: {'yes' if setting.accepting_orders else 'no'}",
            f"- Ordering pause message: {setting.pause_message or 'Not configured'}",
        ]
        settings_lines = [
            "Business settings:",
            f"- Name: {business.name}",
            f"- Description: {business.description or 'Not configured'}",
            f"- Address: {business.address or 'Not configured'}",
            f"- Contact phone: {business.contact_phone or 'Not configured'}",
            f"- Contact email: {business.contact_email or 'Not configured'}",
            f"- Hours: {business.business_hours or {}}",
            f"- Currency: {setting.currency}",
        ]
        persona_lines = [
            "Assistant persona:",
            f"- Bot name: {setting.bot_name or business.name + ' Assistant'}",
            f"- Brand voice: {setting.brand_voice or 'warm and friendly'}",
            f"- Response detail level: {setting.response_detail_level or 'balanced'}",
            f"- Fallback escalation: {setting.fallback_escalation_message or 'Offer human handoff politely.'}",
            f"- Custom business rules: {setting.custom_business_rules or 'None configured'}",
        ]

        return ShopSnapshot(
            version=version,
            business_id=business.id,
            business_name=business.name,
            currency=setting.currency,
            catalog_text="\n".join(catalog_lines),
            faqs_text="\n".join(faq_lines),
            policies_text="\n".join(policies_lines),
            settings_text="\n".join(settings_lines),
            persona_text="\n".join(persona_lines),
            knowledge_text="\n".join(knowledge_lines),
            buzzwords_text="\n".join(buzz_lines),
            product_index=product_index,
            faq_index=faq_index,
            knowledge_index=knowledge_index,
            buzzword_index=buzzword_index,
        )

    def prompt_block(self, snapshot: ShopSnapshot) -> str:
        # Static block: deterministic, no timestamps.
        return "\n\n".join(
            [
                snapshot.persona_text,
                snapshot.settings_text,
                snapshot.catalog_text,
                snapshot.faqs_text,
                snapshot.knowledge_text,
                snapshot.policies_text,
                snapshot.buzzwords_text,
            ]
        )


shop_knowledge_cache = ShopKnowledgeCache()
