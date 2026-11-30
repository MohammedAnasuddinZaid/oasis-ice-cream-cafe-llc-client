"""Customer identity, registration and consent services."""

from __future__ import annotations

from datetime import UTC, datetime

from email_validator import EmailNotValidError, validate_email
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from backend.app.db.base import utcnow
from backend.app.db.models.customer import ConsentRecord, Customer
from backend.app.errors import InvalidInput


def _identity(inbound_wa_id: str | None, inbound_bsuid: str | None) -> tuple[str, str | None]:
    primary = inbound_bsuid or inbound_wa_id
    if not primary:
        raise InvalidInput("A verified WhatsApp identifier is required")
    return primary, inbound_wa_id if inbound_wa_id and inbound_wa_id != primary else None


def get_or_create_customer(
    db: Session,
    business_id: str,
    *,
    wa_id: str | None,
    bsuid: str | None,
    display_name: str | None = None,
) -> tuple[Customer, bool]:
    primary, secondary = _identity(wa_id, bsuid)
    customer = db.scalar(
        select(Customer).where(
            Customer.business_id == business_id,
            or_(Customer.whatsapp_id == primary, Customer.whatsapp_id == secondary)
            if secondary
            else Customer.whatsapp_id == primary,
        )
    )
    if customer:
        if display_name and not customer.display_name:
            customer.display_name = display_name[:150]
            db.commit()
        return customer, False
    customer = Customer(
        business_id=business_id,
        whatsapp_id=primary,
        phone_number=secondary or wa_id or None,
        display_name="",  # a WhatsApp profile name is not a verified legal name
        registration_status="INCOMPLETE",
    )
    db.add(customer)
    db.commit()
    db.refresh(customer)
    return customer, True


def validate_email_address(email: str) -> str:
    try:
        return validate_email(email, check_deliverability=False).normalized
    except EmailNotValidError as exc:
        raise InvalidInput("That email address does not look valid") from exc


def update_customer(
    db: Session,
    customer: Customer,
    *,
    name: str | None = None,
    email: str | None = None,
    phone: str | None = None,
) -> Customer:
    if name is not None:
        cleaned = " ".join(name.strip().split())
        if len(cleaned) < 2 or len(cleaned) > 150:
            raise InvalidInput("Please provide a name between 2 and 150 characters")
        customer.verified_name = cleaned
        customer.display_name = cleaned
    if email is not None:
        customer.email = None if email.strip() == "-" else validate_email_address(email)
    if phone is not None:
        digits = "".join(ch for ch in phone if ch.isdigit() or ch == "+")
        if len(digits) < 7 or len(digits) > 16:
            raise InvalidInput("Please provide a valid contact number")
        customer.phone_number = digits
    db.commit()
    db.refresh(customer)
    return customer


def missing_registration_fields(customer: Customer) -> list[str]:
    return [] if customer.verified_name else ["name"]


def mark_registered(db: Session, customer: Customer) -> Customer:
    customer.registration_status = "REGISTERED"
    customer.registered_at = datetime.now(UTC).isoformat()
    db.commit()
    db.refresh(customer)
    return customer


def record_consent(
    db: Session, customer: Customer, *, kind: str, text: str, granted: bool = True
) -> None:
    db.add(
        ConsentRecord(
            customer_id=customer.id,
            kind=kind,
            text=text[:1000],
            granted=granted,
            source="chat",
            created_at=utcnow(),
        )
    )
    db.commit()


def redact_customer(db: Session, customer: Customer) -> None:
    """Remove optional personal data, retaining transactional records as required by law."""
    customer.verified_name = None
    customer.display_name = "Deleted customer"
    customer.email = None
    customer.phone_number = None
    customer.preferences = {}
    customer.registration_status = "REDACTED"
    db.commit()
