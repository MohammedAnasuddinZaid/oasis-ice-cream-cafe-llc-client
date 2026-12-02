"""Developer CLI: setup, seeding, deterministic demo and local simulation."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path


def _configure_output() -> None:
    """Avoid Unicode errors on legacy Windows consoles when printing ₹/✅."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure:
            reconfigure(encoding="utf-8", errors="replace")


def _settings():
    from backend.app.config import get_settings

    get_settings.cache_clear()
    return get_settings()


def cmd_seed(args) -> None:
    from backend.app.db.session import SessionLocal, init_schema
    from backend.app.seed import load_seed

    settings = _settings()
    init_schema(settings)
    with SessionLocal() as db:
        result = load_seed(db, Path(args.file) if args.file else None, force=args.force)
    print("Seed result:", result)


def cmd_create_admin(args) -> None:
    from backend.app.db.session import SessionLocal, init_schema
    from backend.app.security.auth import create_admin

    init_schema(_settings())
    with SessionLocal() as db:
        admin = create_admin(
            db, email=args.email, password=args.password, full_name=args.name or ""
        )
    print(f"Created administrator: {admin.email}")


def cmd_check_config(args) -> None:
    settings = _settings()
    print(
        f"env={settings.app_env} db={settings.database_url} whatsapp={settings.whatsapp_mode} "
        f"ai={settings.ai_provider} graph_api={settings.whatsapp_graph_api_version}"
    )
    print("Configuration is valid. No secrets were printed.")


def cmd_demo(args) -> None:
    """Run the full van-booking journey locally with no external credentials."""
    os.environ["WHATSAPP_MODE"] = "mock"
    os.environ["AI_PROVIDER"] = "mock"
    os.environ["AUTO_CREATE_SCHEMA"] = "true"
    os.environ["DATABASE_URL"] = "sqlite:///./data/demo.db"
    # A deterministic demo starts from a clean, explicitly demo-only database.
    Path("data/demo.db").unlink(missing_ok=True)
    settings = _settings()
    from sqlalchemy import select

    from backend.app.ai.providers.mock import OfflineProvider
    from backend.app.bookings import service as bookings
    from backend.app.bookings.agent import BookingAgent
    from backend.app.conversations.service import get_or_create_conversation
    from backend.app.customers.service import get_or_create_customer
    from backend.app.db.models.booking import Booking, DispatchOffer, Driver
    from backend.app.db.session import SessionLocal, init_schema
    from backend.app.seed import load_seed

    init_schema(settings)
    print(
        "=== SIMULATED LOCAL DEMO — no real WhatsApp messages, no paid APIs, fictional data ==="
    )
    with SessionLocal() as db:
        seed = load_seed(db, force=True)
        print("Seeded business:", seed["business_id"], "drivers:", seed["drivers"])
        customer, created = get_or_create_customer(
            db, seed["business_id"], wa_id="demo-customer", bsuid=None, display_name="Demo Profile"
        )
        conversation = get_or_create_conversation(db, customer.id, seed["business_id"])
        agent = BookingAgent(db, OfflineProvider(), settings)
        print(f"Customer record created: {created}.")

        def say(text: str) -> str:
            print(f"\nCUSTOMER: {text}")
            reply = agent.handle(conversation, text)
            print(f"BOT (simulated): {reply.text}")
            return reply.text

        say("Hi")
        say("English")
        say("My name is Asha")
        say("Al Falah, Abu Dhabi")
        say("yes")
        say("40 people")
        say("next Saturday")
        say("6 pm")
        say("yes")

        booking = db.scalar(select(Booking).order_by(Booking.created_at.desc()))
        if booking is None:
            raise RuntimeError("Demo failed: no booking was created")
        print(
            "\nPERSISTED BOOKING:",
            booking.reference,
            booking.status,
            booking.headcount,
            "guests",
        )

        offer = db.scalar(
            select(DispatchOffer).where(
                DispatchOffer.booking_id == booking.id, DispatchOffer.status == "PENDING"
            )
        )
        if offer is not None:
            driver = db.get(Driver, offer.driver_id)
            assert driver is not None
            accepted = bookings.driver_accept(
                db, settings, booking.id, driver.id, note="demo", provider=None
            )
            print(f"DRIVER {driver.name} ACCEPTED -> status={accepted.status}")
        say("what is my booking status")
        say("please change it to next Friday")
        say("8 pm")
        say("what is my booking status")
        say("cancel my booking")
        say("yes")
        print("=== DEMO COMPLETE ===")


def cmd_simulate(args) -> None:
    os.environ.setdefault("DATABASE_URL", "sqlite:///./data/app.db")
    settings = _settings()
    from backend.app.db.session import SessionLocal, init_schema
    from backend.app.whatsapp.processor import process_webhook
    from backend.app.whatsapp.schemas import InboundMessage, ParsedWebhook

    init_schema(settings)
    inbound = InboundMessage(
        provider_message_id=f"cli-{os.getpid()}-{args.sender}",
        wa_id=args.sender,
        bsuid=None,
        display_name=None,
        phone_number=args.sender,
        text=args.message,
        message_type="text",
        timestamp="0",
    )
    with SessionLocal() as db:
        result = process_webhook(db, ParsedWebhook(messages=(inbound,)), settings=settings)
    print("SIMULATED webhook result:", result)


def main() -> None:
    _configure_output()
    parser = argparse.ArgumentParser(prog="frosty")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("check-config").set_defaults(func=cmd_check_config)
    seed = sub.add_parser("seed")
    seed.add_argument("--file", help="Path to a custom seed JSON file")
    seed.add_argument("--force", action="store_true", help="Update existing seeded business")
    seed.set_defaults(func=cmd_seed)
    admin = sub.add_parser("create-admin")
    admin.add_argument("--email", required=True)
    admin.add_argument("--password", required=True)
    admin.add_argument("--name", default="")
    admin.set_defaults(func=cmd_create_admin)
    demo = sub.add_parser("demo")
    demo.add_argument("--order-number", help="Optional order number to query at the end")
    demo.set_defaults(func=cmd_demo)
    simulate = sub.add_parser("simulate")
    simulate.add_argument("--message", required=True)
    simulate.add_argument("--sender", default="demo-customer")
    simulate.set_defaults(func=cmd_simulate)
    args = parser.parse_args()
    try:
        args.func(args)
    except Exception as exc:
        print(f"ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc


if __name__ == "__main__":
    main()
