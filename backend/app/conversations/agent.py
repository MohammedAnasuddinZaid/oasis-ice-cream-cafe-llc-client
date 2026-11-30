"""Conversational ordering engine: deterministic business rules behind typed tools."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.orm import Session

from backend.app.ai.cag import shop_knowledge_cache
from backend.app.ai.nlu import match_product
from backend.app.ai.orchestrator import AgentOrchestrator
from backend.app.ai.provider import AIProvider
from backend.app.ai.rag import HybridRetriever
from backend.app.cart.service import (
    add_item,
    cart_items,
    clear_cart,
    get_active_cart,
    remove_item,
    set_quantity,
    subtotal_minor,
)
from backend.app.catalog.service import (
    format_money,
    get_business,
    get_business_settings,
    list_products,
    list_variants,
    product_summary,
)
from backend.app.conversations import service as conv
from backend.app.customers import service as customers
from backend.app.db.models.business import Business, BusinessSetting
from backend.app.db.models.commerce import Checkout, Order
from backend.app.db.models.conversation import Conversation
from backend.app.db.models.customer import Customer
from backend.app.delivery.service import (
    format_address,
    parse_address_text,
    validate_address,
)
from backend.app.errors import AppError, InvalidInput
from backend.app.knowledge.service import company_answer, search_faq
from backend.app.orders import service as orders
from backend.app.whatsapp.schemas import ReplyButton

logger = logging.getLogger(__name__)


@dataclass
class AgentReply:
    text: str
    buttons: list[ReplyButton] = field(default_factory=list)


class OrderingAgent:
    def __init__(
        self, db: Session, ai_provider: AIProvider, settings, *, ai_enabled: bool = True
    ) -> None:
        self.db = db
        self.settings = settings
        self._provider = ai_provider
        business = get_business(db)
        if business is None:  # defensive: get_business normally raises
            raise RuntimeError("No business is configured. Run the seed script first.")
        self.business: Business = business
        self.setting: BusinessSetting = get_business_settings(db, self.business.id)
        self.orchestrator = AgentOrchestrator(
            settings, ai_provider, business_ai_enabled=ai_enabled and self.setting.ai_enabled
        )

    def _conversation_context(self, conversation: Conversation) -> dict[str, Any]:
        data = dict(conversation.workflow_data or {})
        recent = list(data.get("recent_messages") or [])[-6:]
        return {
            "last_product_name": data.get("last_product_name"),
            "last_variant_name": data.get("last_variant_name"),
            "pending_clarification": data.get("pending_clarification"),
            "recent_messages": recent,
        }

    def _remember_turn(
        self,
        conversation: Conversation,
        user_text: str,
        reply: AgentReply,
        *,
        last_product_name: str | None = None,
        last_variant_name: str | None = None,
        pending_clarification: object = ...,  # ... = preserve existing
        clear_pending: bool = False,
    ) -> None:
        data = dict(conversation.workflow_data or {})
        recent = list(data.get("recent_messages") or [])
        recent.append({"role": "user", "text": user_text[:300]})
        recent.append({"role": "assistant", "text": reply.text[:300]})
        data["recent_messages"] = recent[-8:]
        if last_product_name is not None:
            data["last_product_name"] = last_product_name
        if last_variant_name is not None:
            data["last_variant_name"] = last_variant_name
        if clear_pending:
            data["pending_clarification"] = None
        elif pending_clarification is not ...:
            data["pending_clarification"] = pending_clarification
        conv.update_workflow_data(self.db, conversation, data)

    def _retriever(self) -> HybridRetriever:
        snapshot = shop_knowledge_cache.get(self.db, self.business.id)
        return HybridRetriever(snapshot)

    def handle(
        self, conversation: Conversation, raw_text: str, *, interactive_id: str | None = None
    ) -> AgentReply:
        """Handle one customer turn. Never raises for customer-caused errors."""
        text = (raw_text or "").strip()
        customer = self.db.get(Customer, conversation.customer_id)
        if customer is None:
            return AgentReply("I could not find your customer record. Please start a new chat.")
        if conversation.handoff_status == "PENDING" and not re.search(
            r"(?i)\b(cancel|start over)\b", text
        ):
            return AgentReply(
                "A member of our team has been asked to help you and will take over shortly. "
                "Your cart is safe. If you want to start again, reply CANCEL."
            )
        context = self._conversation_context(conversation)
        retriever = self._retriever()
        if interactive_id:
            decision = self._decision_from_button(interactive_id, text)
        else:
            product_names = [p["product_name"] for p in retriever.snapshot.product_index]
            # keep unique order
            seen = set()
            uniq_names = []
            for n in product_names:
                if n.lower() in seen:
                    continue
                seen.add(n.lower())
                uniq_names.append(n)
            knowledge = "\n".join(c.text for c in retriever.retrieve(text, limit=4))
            decision = self.orchestrator.decide(
                text, conversation.state, uniq_names, context=context, knowledge=knowledge
            )
        try:
            _tool, args = self.orchestrator.validate(decision, conversation.state)
        except AppError:
            return AgentReply("I cannot do that at this step. Type HELP to see what I can do.")
        handler = getattr(self, f"_tool_{decision.tool}", None)
        if handler is None:
            return AgentReply(self._help_text())
        try:
            reply = handler(conversation, customer, args, text)
        except AppError as exc:
            logger.info(
                "agent_tool_failed",
                extra={"extra_fields": {"tool": decision.tool, "reason": exc.message}},
            )
            return AgentReply(exc.message)
        except Exception:
            logger.exception(
                "agent_unexpected_error", extra={"extra_fields": {"tool": decision.tool}}
            )
            return AgentReply(
                "Something went wrong on our side. Please try again or ask for a person."
            )
        if not isinstance(reply, AgentReply):
            reply = AgentReply(str(reply))
        self._remember_turn(conversation, text or interactive_id or "", reply)
        return reply

    def _decision_from_button(self, interactive_id: str, text: str):
        from backend.app.ai.provider import AgentDecision

        if interactive_id.startswith("CONFIRM:"):
            return AgentDecision(
                tool="confirm_order", arguments={"token": interactive_id.split(":", 1)[1]}
            )
        if interactive_id.startswith("DELIVERY:"):
            return AgentDecision(
                tool="set_delivery_method", arguments={"method": interactive_id.split(":", 1)[1]}
            )
        if interactive_id.startswith("QTY:"):
            _, ref, quantity = interactive_id.split(":", 2)
            return AgentDecision(
                tool="set_cart_quantity", arguments={"variant_ref": ref, "quantity": int(quantity)}
            )
        if interactive_id.startswith("REMOVE:"):
            return AgentDecision(
                tool="remove_cart_item", arguments={"variant_ref": interactive_id.split(":", 1)[1]}
            )
        if interactive_id.startswith("PRODUCT:"):
            return AgentDecision(
                tool="get_product_details", arguments={"query": interactive_id.split(":", 1)[1]}
            )
        if interactive_id in {"CART", "CHECKOUT", "CLEAR", "HUMAN", "HELP"}:
            name = {
                "CART": "get_cart",
                "CHECKOUT": "prepare_checkout",
                "CLEAR": "clear_cart",
                "HUMAN": "request_human_handoff",
                "HELP": "help",
            }[interactive_id]
            return AgentDecision(tool=name, arguments={})
        return AgentDecision(tool="get_company_info", arguments={"question": text})

    # ------------------------------ tools ---------------------------------

    def _bot_name(self) -> str:
        return (getattr(self.setting, "bot_name", "") or "").strip() or f"{self.business.name} assistant"

    def _help_text(self) -> str:
        return (
            f"Hi! I'm {self._bot_name()}. I can help you:\n"
            "? browse flavours and prices\n"
            "? answer questions about our shop and policies\n"
            "? add items to your cart and change quantities\n"
            "? arrange delivery or pickup and place an order\n"
            "? check your order status or call a person\n\n"
            "Just tell me what you need, for example: 'What flavours do you have?' or 'I want two mango tubs'."
        )

    def _tool_help(self, conversation, customer, args, text) -> AgentReply:
        return AgentReply(self._help_text())

    def _tool_get_company_info(self, conversation, customer, args, text) -> AgentReply:
        question = (args.question or text).strip()
        retriever = self._retriever()
        # apply admin buzzwords to improve retrieval
        question = retriever.apply_buzzwords(question) or question
        # direct policy/company facts first
        answer = company_answer(self.business, self.setting, question)
        if answer is None:
            faq_chunks = retriever.search_faqs(question, limit=2)
            if faq_chunks and faq_chunks[0].score >= 0.55:
                answer = faq_chunks[0].data["answer"]
        if answer is None:
            policy_chunks = retriever.search_policies(question, limit=1)
            ql = question.lower()
            if policy_chunks and policy_chunks[0].score >= 0.55:
                if "how" in ql and "order" in ql:
                    answer = (
                        "To order: tell me which flavour and size you want, then I'll help add it to cart. "
                        "I'll ask for your name, delivery or pickup details, then show a checkout summary. "
                        "Your order is placed only after you explicitly confirm with the confirmation code/button."
                    )
                elif any(
                    w in ql
                    for w in (
                        "deliver",
                        "pickup",
                        "payment",
                        "cancel",
                        "refund",
                        "policy",
                        "minimum",
                        "hour",
                        "open",
                        "close",
                        "address",
                        "where",
                    )
                ):
                    answer = company_answer(self.business, self.setting, question) or policy_chunks[0].text[:500]
        if answer is None:
            answer = search_faq(self.db, self.business.id, question)
        if answer is None:
            # Last-resort: give a natural grounded response instead of a dead-end.
            q = question.lower()
            identity_like = bool(
                re.search(r"\bwho\b.*\b(you|u|bot|assistant)\b", q)
                or any(p in q for p in ("who are you", "who ru", "what are you", "your name"))
            )
            if identity_like:
                desc = f" {self.business.description}" if self.business.description else ""
                answer = (
                    f"I'm the virtual assistant for {self.business.name}.{desc} "
                    "I can help with flavours, prices, shop info, and placing orders."
                )
            else:
                conv.update_workflow_data(
                    self.db, conversation, {"pending_clarification": "awaiting_human_or_rephrase"}
                )
                fallback = (getattr(self.setting, "fallback_escalation_message", "") or "").strip()
                if fallback:
                    return AgentReply(fallback)
                return AgentReply(
                    f"I don't have that specific detail configured right now. "
                    f"I can help with {self.business.name}'s menu, prices, delivery/pickup, policies, "
                    "or your order. If you'd like, say 'I want to speak to a person' and I'll connect you."
                )
        conv.update_workflow_data(self.db, conversation, {"pending_clarification": None})
        return AgentReply(answer)

    def _tool_search_products(self, conversation, customer, args, text) -> AgentReply:
        query = (args.query or "").strip()
        qnorm = query.lower()
        wants_other = bool(re.search(r"\b(other|another|different|else|more|any other|something else)\b", qnorm))
        last_name = (conversation.workflow_data or {}).get("last_product_name")
        products = list_products(
            self.db, self.business.id, query=query, category=args.category, limit=args.limit
        )
        if not products and query:
            retriever = self._retriever()
            chunks = retriever.search_products(query, limit=args.limit)
            seen = set()
            matched = []
            for c in chunks:
                pid = c.data["product_id"]
                if pid in seen:
                    continue
                seen.add(pid)
                p = next(
                    (
                        x
                        for x in list_products(
                            self.db, self.business.id, active_only=False, limit=200
                        )
                        if x.id == pid
                    ),
                    None,
                )
                if p and p.active:
                    matched.append(p)
            products = matched[: args.limit]
        if wants_other and last_name and products:
            filtered = [p for p in products if p.name.lower() != last_name.lower()]
            if filtered:
                products = filtered
            else:
                # No other matches for the same query - suggest other catalogue options
                alternatives = [
                    p for p in list_products(self.db, self.business.id, limit=10)
                    if p.name.lower() != last_name.lower()
                ]
                conv.update_workflow_data(self.db, conversation, {"pending_clarification": "awaiting_product_choice"})
                if alternatives:
                    names = ", ".join(p.name for p in alternatives[:5])
                    return AgentReply(
                        f"I don't have another chocolate option besides {last_name}. "
                        f"Other flavours you might like: {names}. Want details on any of these?"
                    )
                return AgentReply(
                    f"{last_name} is currently the only matching option I have. "
                    "Ask 'what flavours do you have?' to see the full menu."
                )
        if not products:
            conv.update_workflow_data(self.db, conversation, {"pending_clarification": "awaiting_product_choice"})
            return AgentReply(
                "I couldn't find a matching product in our catalogue. "
                "Try another flavour name, or ask 'what flavours do you have?'."
            )
        blocks = [
            product_summary(
                p, list_variants(self.db, p.id, self.business.id), self.setting.currency
            )
            for p in products
        ]
        if conv.can_transition(conversation.state, conv.BROWSING):
            conv.transition(self.db, conversation, conv.BROWSING)
        conv.update_workflow_data(
            self.db,
            conversation,
            {
                "last_product_name": (
                    products[0].name
                    if len(products) == 1
                    else conversation.workflow_data.get("last_product_name")
                ),
                "pending_clarification": "awaiting_product_choice" if len(products) > 1 else "awaiting_variant",
            },
        )
        return AgentReply(
            "Here's what we have:\n"
            + "\n\n".join(blocks)
            + "\n\nTo order, tell me the flavour, size and quantity — e.g. 'I want 2 Belgian Chocolate 500 ml'."
        )

    def _tool_get_product_details(self, conversation, customer, args, text) -> AgentReply:
        query = (args.query or text).strip()
        qnorm = query.lower()
        asking_how = bool(re.search(r"\bhow\b|\bdo u\b|\bdo you\b|\bhow to\b", qnorm))
        wants_other = bool(re.search(r"\b(other|another|different|else|any other|something else)\b", qnorm))
        retriever = self._retriever()
        matches = retriever.best_product_matches(query, limit=3)
        if not matches and conversation.workflow_data.get("last_product_name"):
            matches = [{"product_name": conversation.workflow_data["last_product_name"], "score": 1.0}]
        if not matches:
            conv.update_workflow_data(self.db, conversation, {"pending_clarification": "awaiting_product_choice"})
            return AgentReply(
                "I couldn't identify that product. Ask 'what flavours do you have?' to see the menu."
            )
        if (
            len(matches) > 1
            and matches[0]["score"] - matches[1]["score"] < 0.08
            and matches[0]["score"] < 0.92
            and not asking_how
        ):
            options = ", ".join(m["product_name"] for m in matches)
            conv.update_workflow_data(self.db, conversation, {"pending_clarification": "awaiting_product_choice"})
            return AgentReply(f"Did you mean: {options}? Please tell me which one you want.")
        name = matches[0]["product_name"]
        product = next(
            (
                p
                for p in list_products(self.db, self.business.id, query=name, limit=20)
                if p.name.lower() == name.lower()
            ),
            None,
        )
        if product is None:
            return AgentReply("That product is not in our current catalogue.")

        if wants_other:
            # User asked for another/different option in same space
            same_cat = [
                p for p in list_products(self.db, self.business.id, limit=20)
                if p.id != product.id and (not product.category or p.category == product.category)
            ]
            if same_cat:
                names = ", ".join(p.name for p in same_cat[:5])
                conv.update_workflow_data(
                    self.db,
                    conversation,
                    {"last_product_name": product.name, "pending_clarification": "awaiting_product_choice"},
                )
                return AgentReply(
                    f"{product.name} is the one I found for that. Other options you might like: {names}. "
                    "Want details or to add one of these?"
                )
            conv.update_workflow_data(
                self.db, conversation, {"last_product_name": product.name, "pending_clarification": None}
            )
            return AgentReply(
                f"{product.name} is currently the only option I have in that category. "
                "Ask 'what flavours do you have?' to see the full menu."
            )
        variants = list_variants(self.db, product.id, self.business.id)
        detail = [product_summary(product, variants, self.setting.currency)]
        if product.ingredients:
            detail.append(f"Ingredients: {product.ingredients}")
        if product.allergens:
            detail.append(f"Allergens: {product.allergens}")
        if product.dietary:
            detail.append(f"Dietary info: {product.dietary}")
        conv.update_workflow_data(
            self.db,
            conversation,
            {
                "last_product_name": product.name,
                "last_variant_name": variants[0].name if len(variants) == 1 else None,
                "pending_clarification": "awaiting_variant" if len(variants) > 1 else "awaiting_add_confirmation",
            },
        )
        if asking_how:
            prompt = (
                f"To order {product.name}, tell me the size and quantity you want. "
                "I can add it to your cart, then we'll collect your name, delivery/pickup details, and checkout. "
                "Your order is placed only after you explicitly confirm with the confirmation code."
            )
        else:
            prompt = "Which size would you like?" if len(variants) > 1 else "Would you like me to add it to your cart?"
        return AgentReply("\n".join(detail) + f"\n\n{prompt}")

    def _tool_get_cart(self, conversation, customer, args, text) -> AgentReply:
        cart = get_active_cart(self.db, customer.id, self.business.id, create=False)
        items = cart_items(self.db, cart.id) if cart else []
        if not items:
            return AgentReply("Your cart is empty. Ask me what flavours we have to get started.")
        lines = ["*Your cart*"]
        for item in items:
            lines.append(
                f"• {item.quantity} × {item.product_name} — {item.variant_name}"
                + (f" ({item.size_label})" if item.size_label else "")
                + f" — {format_money(item.quantity * item.unit_price_minor, self.setting.currency)}"
            )
        lines.append(f"Subtotal: {format_money(subtotal_minor(items), self.setting.currency)}")
        lines.append("Tell me to change a quantity, remove an item, or 'checkout'.")
        conv.transition(self.db, conversation, conv.REVIEWING_CART, force=True)
        return AgentReply("\n".join(lines))

    def _resolve_variant(self, query: str, hint: str | None):
        retriever = self._retriever()
        matches = retriever.best_product_matches(query, limit=3)
        name = matches[0]["product_name"] if matches else match_product(
            query, [p.name for p in list_products(self.db, self.business.id, limit=100)]
        )
        if not name:
            raise InvalidInput(
                f"I don't recognise '{query}'. Ask for our flavours to see the menu."
            )
        product = next(
            (
                p
                for p in list_products(self.db, self.business.id, query=name, limit=20)
                if p.name.lower() == name.lower()
            ),
            None,
        )
        if product is None:
            raise InvalidInput("That product is not available.")
        variants = list_variants(self.db, product.id, self.business.id)
        if not variants:
            raise InvalidInput(f"{product.name} is currently out of stock.")
        chosen = None
        if hint:
            chosen = next(
                (
                    v
                    for v in variants
                    if hint.lower() in v.name.lower() or hint.lower() in v.size_label.lower()
                ),
                None,
            )
        if chosen is None and len(variants) > 1 and not hint:
            raise InvalidInput(
                f"Which size of {product.name} would you like? "
                + ", ".join(f"{v.name} ({format_money(v.price_minor, self.setting.currency)})" for v in variants)
            )
        return (chosen or variants[0]), product

    def _perform_add(self, customer: Customer, conversation: Conversation, items) -> str:
        missing = customers.missing_registration_fields(customer)
        if missing:
            pending = list(conversation.workflow_data.get("pending_items", []))
            pending.extend([i.model_dump() for i in items])
            conv.update_workflow_data(
                self.db,
                conversation,
                {
                    "pending_items": pending,
                    "pending_clarification": "awaiting_name",
                    "last_product_name": (
                        items[0].query
                        if items
                        else conversation.workflow_data.get("last_product_name")
                    ),
                },
            )
            conv.transition(self.db, conversation, conv.REGISTRATION, force=True)
            product_hint = f" for {items[0].query}" if items else ""
            return (
                f"Happy to add that{product_hint}! Before I do, I need your name so we can label the order correctly. "
                "What's your name? (A WhatsApp display name is not enough.)"
            )
        cart = get_active_cart(self.db, customer.id, self.business.id)
        assert cart is not None
        added: list[str] = []
        last_product = None
        last_variant = None
        for selection in items:
            variant, product = self._resolve_variant(selection.query, selection.variant_hint)
            add_item(self.db, cart, variant.id, selection.quantity, self.setting)
            added.append(f"{selection.quantity} × {product.name} ({variant.name})")
            last_product = product.name
            last_variant = variant.name
        conv.transition(self.db, conversation, conv.COLLECTING_ORDER_ITEMS, force=True)
        conv.update_workflow_data(
            self.db,
            conversation,
            {
                "last_product_name": last_product,
                "last_variant_name": last_variant,
                "pending_clarification": None,
            },
        )
        return (
            "Added: " + ", ".join(added) + ". Tell me if you want anything else, or say 'checkout'."
        )

    def _tool_add_to_cart(self, conversation, customer, args, text) -> AgentReply:
        from backend.app.ai.tools.registry import CartSelection

        selections = list(args.items) if args.items else []
        if not selections:
            # try to resolve from context/text
            ctx = self._conversation_context(conversation)
            query = text
            if ctx.get("last_product_name") and re.search(r"\b(it|that|this|one|them)\b", text.lower()):
                query = str(ctx["last_product_name"])
            retriever = self._retriever()
            match = retriever.resolve_product(query)
            if not match and ctx.get("last_product_name"):
                match = {"product_name": ctx["last_product_name"]}
            if not match:
                conv.update_workflow_data(self.db, conversation, {"pending_clarification": "awaiting_product_choice"})
                return AgentReply("Which product would you like to add to cart? You can say a flavour and size.")
            selections = [CartSelection(query=match["product_name"], quantity=1)]
        try:
            return AgentReply(self._perform_add(customer, conversation, selections))
        except InvalidInput as exc:
            # preserve context for follow-up like "500 ml"
            if "Which size of" in exc.message:
                product = selections[0].query
                conv.update_workflow_data(
                    self.db,
                    conversation,
                    {"last_product_name": product, "pending_clarification": "awaiting_variant"},
                )
            raise

    def _tool_change_cart_item(self, conversation, customer, args, text) -> AgentReply:
        cart = get_active_cart(self.db, customer.id, self.business.id, create=False)
        if cart is None:
            return AgentReply("Your cart is empty, so there's nothing to change.")
        existing = cart_items(self.db, cart.id)
        target = next(
            (
                i
                for i in existing
                if match_product(args.from_query, [i.product_name]) == i.product_name
            ),
            None,
        )
        if target is None:
            return AgentReply(f"I couldn't find '{args.from_query}' in your cart.")
        remove_item(self.db, cart, target.variant_id)
        from backend.app.ai.tools.registry import CartSelection

        selection = CartSelection(query=args.to_query, quantity=args.quantity)
        return AgentReply("Changed. " + self._perform_add(customer, conversation, [selection]))

    def _tool_set_cart_quantity(self, conversation, customer, args, text) -> AgentReply:
        cart = get_active_cart(self.db, customer.id, self.business.id, create=False)
        if cart is None:
            return AgentReply("Your cart is empty.")
        items = cart_items(self.db, cart.id)
        item = next(
            (
                i
                for i in items
                if i.variant_id.startswith(args.variant_ref)
                or match_product(args.variant_ref, [i.product_name]) == i.product_name
            ),
            None,
        )
        if item is None:
            return AgentReply("I couldn't find that item in your cart.")
        set_quantity(self.db, cart, item.variant_id, args.quantity, self.setting)
        return AgentReply(
            f"Updated {item.product_name} to {args.quantity}."
            if args.quantity
            else f"Removed {item.product_name}."
        )

    def _tool_remove_cart_item(self, conversation, customer, args, text) -> AgentReply:
        cart = get_active_cart(self.db, customer.id, self.business.id, create=False)
        if cart is None:
            return AgentReply("Your cart is empty.")
        items = cart_items(self.db, cart.id)
        item = next(
            (
                i
                for i in items
                if i.variant_id.startswith(args.variant_ref)
                or match_product(args.variant_ref, [i.product_name]) == i.product_name
            ),
            None,
        )
        if item is None:
            return AgentReply("I couldn't find that item in your cart.")
        remove_item(self.db, cart, item.variant_id)
        return AgentReply(f"Removed {item.product_name} from your cart.")

    def _tool_clear_cart(self, conversation, customer, args, text) -> AgentReply:
        cart = get_active_cart(self.db, customer.id, self.business.id, create=False)
        if cart:
            clear_cart(self.db, cart)
        conv.update_workflow_data(
            self.db,
            conversation,
            {"address_draft": {}, "pending_items": [], "delivery_method": None},
        )
        conv.transition(self.db, conversation, conv.IDLE, force=True)
        return AgentReply("Your cart is cleared and we're starting fresh. What would you like?")

    def _tool_start_registration(self, conversation, customer, args, text) -> AgentReply:
        return AgentReply(
            "I can register you in a moment. Please tell me your name "
            + ("and email address if you'd like order updates: " if not customer.email else ": ")
        )

    def _tool_update_registration(self, conversation, customer, args, text) -> AgentReply:
        updates = {
            k: v
            for k, v in args.model_dump().items()
            if k == "consent" or (k in {"name", "email", "phone"} and v)
        }
        response = []
        if args.consent:
            customers.record_consent(
                self.db,
                customer,
                kind="privacy_notice",
                text=self.setting.privacy_notice
                or "Consent to process details for order fulfilment",
                granted=True,
            )
            response.append("Thanks, I've recorded your consent.")
        if any(k != "consent" for k in updates):
            customers.update_customer(
                self.db, customer, **{k: v for k, v in updates.items() if k != "consent"}
            )
            response.append("Saved your details.")
        missing = customers.missing_registration_fields(customer)
        if missing:
            conv.update_workflow_data(self.db, conversation, {"pending_clarification": "awaiting_name"})
            msg = " ".join(response).strip()
            suffix = "I still need your name. What's your name?"
            return AgentReply((msg + " " + suffix).strip() if msg else suffix)
        if customer.registration_status != "REGISTERED":
            customers.mark_registered(self.db, customer)
        pending = conversation.workflow_data.get("pending_items") or []
        result = ""
        if pending:
            from backend.app.ai.tools.registry import CartSelection

            selections = [CartSelection(**item) for item in pending[:5]]
            conv.update_workflow_data(self.db, conversation, {"pending_items": []})
            result = " " + self._perform_add(customer, conversation, selections)
        if conversation.state == conv.REGISTRATION:
            conv.transition(self.db, conversation, conv.COLLECTING_ORDER_ITEMS, force=True)
        conv.update_workflow_data(self.db, conversation, {"pending_clarification": None})
        return AgentReply(
            " ".join(response)
            + " You're registered."
            + result
            + " You can now browse flavours or continue with your cart."
        )

    def _tool_set_delivery_method(self, conversation, customer, args, text) -> AgentReply:
        method = args.method
        if method not in {"delivery", "pickup"}:
            raise InvalidInput("Please choose either delivery or pickup")
        if method == "pickup" and not self.setting.pickup_enabled:
            raise InvalidInput("Sorry, pickup is not available right now")
        if method == "delivery" and "delivery" not in (self.setting.ordering_methods or []):
            raise InvalidInput("Sorry, delivery is not available right now")
        missing = customers.missing_registration_fields(customer)
        if missing:
            conv.update_workflow_data(self.db, conversation, {"pending_delivery_method": method})
            conv.transition(self.db, conversation, conv.REGISTRATION, force=True)
            return AgentReply("I'll arrange that. First, what's your name?")
        conv.update_workflow_data(self.db, conversation, {"delivery_method": method})
        if method == "delivery":
            conv.transition(self.db, conversation, conv.COLLECTING_ADDRESS, force=True)
            conv.update_workflow_data(self.db, conversation, {"pending_clarification": "awaiting_address"})
            return AgentReply(
                "Great — delivery. Please send your delivery address as: "
                "name, house/street, area, city, PIN code. "
                "For example: 'Asha Rao, 12 Lake Road, Indiranagar, Bengaluru, 560038'."
            )
        conv.transition(self.db, conversation, conv.REVIEWING_CART, force=True)
        conv.update_workflow_data(self.db, conversation, {"pending_clarification": "awaiting_checkout"})
        return AgentReply("Great — pickup. When you're ready, say 'checkout' to see your total.")

    def _tool_save_delivery_address(self, conversation, customer, args, text) -> AgentReply:
        previous = conversation.workflow_data.get("address_draft") or {}
        supplied = args.text or text
        confirming = bool(
            previous.get("line1")
            and re.search(r"(?i)\b(confirm|correct|yes|ok|okay|right)\b", supplied)
        )
        draft = parse_address_text(supplied, previous)
        if confirming and draft.get("line1"):
            draft["confirmed"] = True
        ok, errors = validate_address(draft)
        if not ok:
            conv.update_workflow_data(
                self.db,
                conversation,
                {"address_draft": draft, "pending_clarification": "awaiting_address"},
            )
            conv.transition(self.db, conversation, conv.COLLECTING_ADDRESS, force=True)
            return AgentReply(
                "I still need: " + ", ".join(errors) + ". Please send the complete address."
            )
        conv.update_workflow_data(
            self.db, conversation, {"address_draft": draft, "delivery_method": "delivery"}
        )
        conv.transition(self.db, conversation, conv.REVIEWING_CART, force=True)
        if confirming:
            conv.update_workflow_data(self.db, conversation, {"pending_clarification": "awaiting_checkout"})
            return AgentReply(
                "Address confirmed. Say 'checkout' when you're ready to review your order."
            )
        conv.update_workflow_data(self.db, conversation, {"pending_clarification": "awaiting_address_confirmation"})
        return AgentReply(
            "Got it — delivery to:\n"
            + format_address(draft)
            + "\nIs that correct? Reply 'yes, confirm address' or send a corrected address."
        )

    def _pending_checkout(self, customer: Customer, conversation: Conversation) -> Checkout | None:
        from sqlalchemy import select

        return self.db.scalar(
            select(Checkout)
            .where(
                Checkout.customer_id == customer.id,
                Checkout.status == "PENDING",
            )
            .order_by(Checkout.created_at.desc())
        )

    def _tool_calculate_order_quote(self, conversation, customer, args, text) -> AgentReply:
        cart = get_active_cart(self.db, customer.id, self.business.id, create=False)
        if cart is None or not cart_items(self.db, cart.id):
            return AgentReply("Your cart is empty.")
        data = conversation.workflow_data or {}
        method = data.get("delivery_method") or (
            "delivery" if data.get("address_draft") else "pickup"
        )
        address = data.get("address_draft") or {}
        try:
            from backend.app.catalog.service import get_business_settings

            quote = orders.build_quote(
                self.db,
                cart=cart,
                setting=get_business_settings(self.db, self.business.id),
                method=method,
                address=address,
            )
        except AppError as exc:
            return AgentReply(exc.message)
        lines = [
            f"Current total: *{format_money(quote.total_minor, quote.currency)}* "
            f"(items {format_money(quote.subtotal_minor, quote.currency)} + "
            f"{quote.delivery_label} {format_money(quote.delivery_fee_minor, quote.currency)})"
        ]
        return AgentReply("\n".join(lines) + "\nSay 'checkout' to review and confirm.")

    def _tool_prepare_checkout(self, conversation, customer, args, text) -> AgentReply:
        if customers.missing_registration_fields(customer):
            conv.update_workflow_data(self.db, conversation, {"pending_checkout": True})
            conv.transition(self.db, conversation, conv.REGISTRATION, force=True)
            return AgentReply("Before checkout I need your name. What's your name?")
        cart = get_active_cart(self.db, customer.id, self.business.id, create=False)
        if cart is None or not cart_items(self.db, cart.id):
            return AgentReply("Your cart is empty. Let's pick a flavour first.")
        data = conversation.workflow_data or {}
        method = data.get("delivery_method")
        if not method:
            return AgentReply(
                "Would you like *delivery* or *pickup*?",
                [
                    ReplyButton("DELIVERY:delivery", "Delivery"),
                    ReplyButton("DELIVERY:pickup", "Pickup"),
                ],
            )
        address = data.get("address_draft") or {}
        if method == "delivery":
            ok, errors = validate_address(address)
            if not ok:
                conv.transition(self.db, conversation, conv.COLLECTING_ADDRESS, force=True)
                return AgentReply(
                    "I need a complete delivery address first: " + ", ".join(errors) + "."
                )
        try:
            checkout = orders.prepare_checkout(
                self.db,
                customer=customer,
                cart=cart,
                setting=self.setting,
                method=method,
                address=address if method == "delivery" else {},
                payment_method="Cash on delivery"
                if "Cash on delivery" in (self.setting.payment_methods or [])
                else "Pay at pickup",
            )
        except AppError as exc:
            return AgentReply(exc.message)
        conv.update_workflow_data(
            self.db,
            conversation,
            {"checkout_token": checkout.confirmation_token, "checkout_id": checkout.id},
        )
        conv.transition(self.db, conversation, conv.AWAITING_ORDER_CONFIRMATION, force=True)
        summary = orders.quote_text(self.db, checkout)
        return AgentReply(
            summary,
            [
                ReplyButton(f"CONFIRM:{checkout.confirmation_token}", "Confirm order"),
                ReplyButton("CLEAR", "Cancel"),
            ],
        )

    def _tool_confirm_order(self, conversation, customer, args, text) -> AgentReply:
        if conversation.state != conv.AWAITING_ORDER_CONFIRMATION:
            return AgentReply(
                "Please review a cart and ask for checkout before confirming. Say 'checkout' to get a summary."
            )
        token = (args.token or "").strip().lower()
        if not token:
            checkout = self._pending_checkout(customer, conversation)
            token = checkout.confirmation_token if checkout else ""
            if not token:
                return AgentReply("There's no pending order to confirm.")
        else:
            from sqlalchemy import select

            candidates = list(
                self.db.scalars(select(Checkout).where(Checkout.customer_id == customer.id)).all()
            )
            matches = [
                c
                for c in candidates
                if c.confirmation_token.lower().startswith(token)
                or token in c.confirmation_token.lower()
            ]
            checkout = matches[0] if len(matches) == 1 else None
            if checkout is None:
                return AgentReply("I couldn't match that confirmation code to a pending order.")
            token = checkout.confirmation_token
        try:
            order: Order = orders.confirm_order(
                self.db, customer=customer, confirmation_token=token
            )
        except AppError as exc:
            return AgentReply(exc.message)
        conv.transition(self.db, conversation, conv.ORDER_CONFIRMED)
        conv.update_workflow_data(
            self.db,
            conversation,
            {
                "checkout_token": None,
                "checkout_id": None,
                "address_draft": {},
                "delivery_method": None,
            },
        )
        return AgentReply(
            f"✅ Your order is confirmed! *Order number: {order.order_number}*\n"
            f"Total: {format_money(order.total_minor, order.currency)}\n"
            + (
                "We'll deliver to:\n" + format_address(order.address_snapshot or {})
                if order.delivery_method == "delivery"
                else "Pickup at our store."
            )
            + "\nPayment is pending — no payment has been taken in chat. "
            "Ask 'order status' any time."
        )

    def _tool_get_order_status(self, conversation, customer, args, text) -> AgentReply:
        try:
            order = (
                orders.get_order_by_number(self.db, customer, args.order_number)
                if args.order_number
                else orders.latest_order(self.db, customer)
            )
        except AppError as exc:
            return AgentReply(exc.message)
        if order is None:
            return AgentReply("You don't have any confirmed orders yet.")
        return AgentReply(
            f"Order *{order.order_number}*: {order.status.replace('_', ' ').title()}. "
            f"Payment: {order.payment_status.replace('_', ' ').title()}. "
            f"Total: {format_money(order.total_minor, order.currency)}."
        )

    def _tool_request_human_handoff(self, conversation, customer, args, text) -> AgentReply:
        conv.start_handoff(self.db, conversation, args.reason or text[:300])
        contact = (
            " You can also reach us at " + self.business.contact_phone + "."
            if self.business.contact_phone
            else ""
        )
        return AgentReply(
            "I've recorded your request for a person. A staff member can see it in the admin handoff queue. "
            "I have not sent a separate notification." + contact
        )
