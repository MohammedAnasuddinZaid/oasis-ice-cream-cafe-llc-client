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
    """Run the full customer journey locally with no external credentials."""
    os.environ["WHATSAPP_MODE"] = "mock"
    os.environ["AI_PROVIDER"] = "mock"
    os.environ["AUTO_CREATE_SCHEMA"] = "true"
    os.environ["DATABASE_URL"] = "sqlite:///./data/demo.db"
    # A deterministic demo starts from a clean, explicitly demo-only database.
    Path("data/demo.db").unlink(missing_ok=True)
    settings = _settings()
    from backend.app.ai.providers.mock import OfflineProvider
    from backend.app.conversations.agent import OrderingAgent
    from backend.app.conversations.service import get_or_create_conversation
    from backend.app.customers.service import get_or_create_customer, missing_registration_fields
    from backend.app.db.session import SessionLocal, init_schema
    from backend.app.orders.service import confirm_order, get_order_by_number
    from backend.app.seed import load_seed

    init_schema(settings)
    print("=== SIMULATED LOCAL DEMO — no real WhatsApp messages, no paid APIs, fictional data ===")
    with SessionLocal() as db:
        seed = load_seed(db, force=True)
        print("Seeded:", seed["business_id"])
        customer, created = get_or_create_customer(
            db, seed["business_id"], wa_id="demo-customer", bsuid=None, display_name="Demo Profile"
        )
        conversation = get_or_create_conversation(db, customer.id, seed["business_id"])
        agent = OrderingAgent(db, OfflineProvider(), settings)
        print(
            f"Customer record created: {created}; profile name is NOT treated as a verified name."
        )

        def say(text: str) -> None:
            print(f"\nCUSTOMER: {text}")
            reply = agent.handle(conversation, text)
            print(f"BOT (simulated): {reply.text}")

        say("Hi")
        say("What flavours do you have?")
        say("How much is Belgian Chocolate 500 ml?")
        say("I want two Belgian Chocolate and one Mango Sorbet")
        print("Registration missing fields:", missing_registration_fields(customer))
        say("My name is Asha Rao")
        say("I want two Belgian Chocolate 500 ml and one Mango Sorbet 500 ml")
        say("delivery")
        say("Asha Rao, 12 Lake Road, Indiranagar, Bengaluru, 560038")
        say("yes, confirm address")
        say("checkout")
        token = (conversation.workflow_data or {}).get("checkout_token", "")
        if not token:
            raise RuntimeError("Demo failed: no checkout token was created")
        say("confirm " + token[:8])
        order = get_order_by_number(db, customer, args.order_number or _latest_number(db, customer))
        print(
            "\nPERSISTED ORDER:",
            order.order_number,
            order.status,
            order.total_minor,
            order.currency,
        )
        replay = confirm_order(db, customer=customer, confirmation_token=token)
        print("Duplicate confirmation returned the SAME order:", replay.id == order.id)
        say("order status")
        print("=== DEMO COMPLETE ===")


def _latest_number(db, customer) -> str:
    from backend.app.orders.service import latest_order

    order = latest_order(db, customer)
    if order is None:
        raise RuntimeError("No persisted order")
    return order.order_number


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
