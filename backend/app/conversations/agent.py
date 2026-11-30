"""Conversational ordering engine: deterministic business rules behind typed tools."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Any

from rapidfuzz import fuzz
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.ai.cag import shop_knowledge_cache
from backend.app.ai.nlu import extract_variant_hint, match_product
from backend.app.ai.orchestrator import AgentOrchestrator
from backend.app.ai.provider import AIProvider
from backend.app.ai.rag import HybridRetriever, normalize_text
from backend.app.cart.service import (
    add_items,
    adjust_quantity,
    cart_items,
    clear_cart,
    get_active_cart,
    remove_item,
    replace_item,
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
    address_to_dict,
    apply_address_correction,
    find_zone,
    format_address,
    latest_saved_address,
    parse_address_text,
    remember_address,
    validate_address,
)
from backend.app.errors import AppError, InvalidInput
from backend.app.knowledge.gaps import record_gap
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

    def _ensure_ordering_open(self) -> None:
        if not bool(getattr(self.setting, "accepting_orders", True)):
            message = (getattr(self.setting, "pause_message", "") or "").strip()
            raise InvalidInput(
                message
                or f"{self.business.name} is not accepting new orders right now. "
                "Please try again later."
            )

    @staticmethod
    def _looks_like_noise(text: str) -> bool:
        compact = re.sub(r"[^a-z0-9]+", "", (text or "").lower())
        if not compact:
            return True
        if len(compact) < 2:
            return True
        if len(compact) >= 6:
            if len(set(compact)) <= 2:
                return True
            if re.search(r"(.)\1{4,}", compact):
                return True
            if not re.search(r"[aeiou]", compact):
                return True
        return False

    @staticmethod
    def _size_signature(text: str) -> tuple[float, str] | None:
        raw = (text or "").lower().replace(",", ".")
        match = re.search(
            r"(\d+(?:\.\d+)?)\s*(ml|millilit(?:re|er)s?|l|lit(?:re|er)s?|kg|kilograms?|g|grams?)\b",
            raw,
        )
        if match:
            amount = float(match.group(1))
            unit = match.group(2)
            if unit.startswith(("l", "lit")):
                return (amount * 1000.0, "ml")
            if unit.startswith(("ml", "millilit")):
                return (amount, "ml")
            if unit.startswith(("kg", "kilogram")):
                return (amount * 1000.0, "g")
            return (amount, "g")
        if re.search(r"\bhalf\b", raw):
            return (500.0, "ml")
        return None

    def _variant_matches(self, item, hint: str) -> bool:
        hint_norm = normalize_text(hint)
        label = getattr(item, "variant_name", None) or getattr(item, "name", "")
        hay = normalize_text(f"{label} {getattr(item, 'size_label', '')}")
        if hint_norm and hint_norm in hay:
            return True
        if hint_norm and hay and hay in hint_norm:
            return True
        hint_size = self._size_signature(hint)
        item_size = self._size_signature(hay)
        return hint_size is not None and hint_size == item_size

    def _cart_match(self, items, ref: str):
        """Resolve a natural-language cart reference, refusing to guess between sizes."""
        if not items:
            return None, []
        ref_norm = normalize_text(ref)
        if not ref_norm:
            if len(items) == 1:
                return items[0], []
            return None, items
        if re.search(r"\bfirst\b", ref_norm):
            return items[0], []
        if re.search(r"\blast\b", ref_norm):
            return items[-1], []
        for item in items:
            if len(ref_norm) >= 6 and item.variant_id.startswith(ref_norm):
                return item, []
        hint = extract_variant_hint(ref)
        scored: list[tuple[float, object]] = []
        for item in items:
            product_norm = normalize_text(item.product_name)
            variant_norm = normalize_text(f"{item.variant_name} {item.size_label}")
            product_score = max(
                fuzz.WRatio(ref_norm, product_norm),
                fuzz.token_set_ratio(ref_norm, product_norm),
                fuzz.partial_ratio(ref_norm, product_norm),
            ) / 100.0
            variant_score = fuzz.token_set_ratio(ref_norm, variant_norm) / 100.0
            if hint and self._variant_matches(item, hint):
                variant_score = max(variant_score, 0.96)
            if product_norm and product_norm in ref_norm:
                product_score = max(product_score, 0.98)
            if variant_norm and variant_norm in ref_norm:
                variant_score = max(variant_score, 0.98)
            score = max(product_score, variant_score)
            if score >= 0.6:
                scored.append((score, item))
        if not scored:
            return None, []
        scored.sort(key=lambda pair: pair[0], reverse=True)
        top_score = scored[0][0]
        top = [item for score, item in scored if score >= top_score - 0.04]
        if len(top) == 1:
            return top[0], []
        if hint:
            matching = [item for item in top if self._variant_matches(item, hint)]
            if len(matching) == 1:
                return matching[0], []
        return None, top

    @staticmethod
    def _ambiguous_cart_reply(items) -> str:
        options = ", ".join(
            f"{item.product_name} ({item.variant_name}"
            + (f", {item.size_label}" if item.size_label else "")
            + ")"
            for item in items[:4]
        )
        return f"You have more than one matching item: {options}. Which one do you mean?"

    def handle(
        self, conversation: Conversation, raw_text: str, *, interactive_id: str | None = None
    ) -> AgentReply:
        """Handle one customer turn. Never raises for customer-caused errors."""
        text = (raw_text or "").strip()
        customer = self.db.get(Customer, conversation.customer_id)
        if customer is None:
            return AgentReply("I could not find your customer record. Please start a new chat.")
        if conversation.handoff_status == "PENDING":
            if re.search(r"(?i)\b(cancel|start over)\b", text):
                conv.resolve_handoff(self.db, conversation)
                conv.update_workflow_data(
                    self.db,
                    conversation,
                    {"pending_clarification": None, "pending_items": []},
                )
                return AgentReply(
                    "Okay, I've cancelled the handoff request and you're back with me. "
                    "Your cart is safe. What would you like to do?"
                )
            return AgentReply(
                "A member of our team has been asked to help you and will take over shortly. "
                "Your cart is safe. If you want to start again, reply CANCEL."
            )
        if not text and not interactive_id:
            return AgentReply(
                "I didn't receive any text. Tell me what you'd like, or type HELP to see the menu."
            )
        if not interactive_id and self._looks_like_noise(text):
            return AgentReply(
                "I didn't quite catch that. You can ask about flavours, prices, delivery, "
                "or your order. If you'd like a person, say 'human'."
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
                record_gap(self.db, self.business.id, question)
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

    def _variant_options(self, product, variants) -> str:
        return ", ".join(
            f"{v.name}"
            + (f" ({v.size_label})" if v.size_label else "")
            + f" — {format_money(v.price_minor, self.setting.currency)}"
            for v in variants
        )

    def _resolve_variant(self, query: str, hint: str | None):
        retriever = self._retriever()
        matches = retriever.best_product_matches(query, limit=5)
        unique: list[dict[str, Any]] = []
        seen: set[str] = set()
        for match in matches:
            key = str(match["product_name"]).lower()
            if key in seen:
                continue
            seen.add(key)
            unique.append(match)
        name: str | None = None
        if unique and float(unique[0].get("score", 0)) >= 0.55:
            if (
                len(unique) > 1
                and float(unique[0]["score"]) - float(unique[1]["score"]) < 0.08
                and float(unique[0]["score"]) < 0.92
            ):
                options = ", ".join(str(match["product_name"]) for match in unique[:4])
                raise InvalidInput(
                    f"Did you mean: {options}? Please tell me which one you want."
                )
            name = str(unique[0]["product_name"])
        if not name:
            name = match_product(
                query, [p.name for p in list_products(self.db, self.business.id, limit=100)]
            )
        if not name:
            raise InvalidInput(
                f"I don't recognise '{query}'. Ask for our flavours to see the menu."
            )
        product = next(
            (
                p
                for p in list_products(self.db, self.business.id, query=name, limit=50)
                if p.name.lower() == name.lower()
            ),
            None,
        )
        if product is None:
            raise InvalidInput("That product is not available.")
        variants = list_variants(self.db, product.id, self.business.id)
        if not variants:
            raise InvalidInput(f"{product.name} is currently out of stock.")
        if hint:
            hint_norm = normalize_text(hint)
            if hint_norm in {"large", "family"}:
                return variants[-1], product
            if hint_norm in {"small", "single"}:
                return variants[0], product
            if hint_norm == "medium" and len(variants) >= 2:
                return variants[len(variants) // 2], product
            matching = [variant for variant in variants if self._variant_matches(variant, hint)]
            if len(matching) == 1:
                return matching[0], product
            if len(matching) > 1:
                raise InvalidInput(
                    f"Which size of {product.name} would you like? "
                    + self._variant_options(product, matching)
                )
            if len(variants) == 1:
                only = variants[0]
                raise InvalidInput(
                    f"We only have {only.name}"
                    + (f" ({only.size_label})" if only.size_label else "")
                    + f" for {product.name} — "
                    + format_money(only.price_minor, self.setting.currency)
                    + ". Would you like that?"
                )
            raise InvalidInput(
                f"We don't have that size for {product.name}. Available: "
                + self._variant_options(product, variants)
            )
        if len(variants) > 1:
            raise InvalidInput(
                f"Which size of {product.name} would you like? "
                + self._variant_options(product, variants)
            )
        return variants[0], product

    def _perform_add(self, customer: Customer, conversation: Conversation, items) -> str:
        self._ensure_ordering_open()
        if not items:
            raise InvalidInput("Tell me which flavour and size you'd like.")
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
        workflow = conversation.workflow_data or {}
        last_product_name = workflow.get("last_product_name")
        last_variant_name = workflow.get("last_variant_name")
        resolved: list[tuple[str, int]] = []
        labels: list[str] = []
        last_product = None
        last_variant = None
        for selection in items:
            preferred = None
            if (
                last_product_name
                and last_variant_name
                and normalize_text(last_product_name) in normalize_text(selection.query)
            ):
                preferred = str(last_variant_name)
            variant, product = self._resolve_variant(
                selection.query, selection.variant_hint or preferred
            )
            resolved.append((variant.id, selection.quantity))
            labels.append(f"{selection.quantity} × {product.name} ({variant.name})")
            last_product = product.name
            last_variant = variant.name
        add_items(self.db, cart, resolved, self.setting)
        conv.transition(self.db, conversation, conv.COLLECTING_ORDER_ITEMS, force=True)
        conv.update_workflow_data(
            self.db,
            conversation,
            {
                "last_product_name": last_product,
                "last_variant_name": last_variant,
                "pending_clarification": None,
                "pending_items": [],
            },
        )
        return (
            "Added: " + ", ".join(labels) + ". Tell me if you want anything else, or say 'checkout'."
        )

    def _tool_add_to_cart(self, conversation, customer, args, text) -> AgentReply:
        from backend.app.ai.tools.registry import CartSelection

        selections = list(args.items) if args.items else []
        if not selections:
            # try to resolve from context/text
            ctx = self._conversation_context(conversation)
            query = text
            if ctx.get("last_product_name") and re.search(
                r"\b(it|that|this|one|them|same)\b", text.lower()
            ):
                query = str(ctx["last_product_name"])
            retriever = self._retriever()
            match = retriever.resolve_product(query)
            if not match and ctx.get("last_product_name") and (
                re.search(r"\b(it|that|this|one|them|same)\b", text.lower())
                or len(normalize_text(text).split()) <= 2
            ):
                match = {"product_name": ctx["last_product_name"]}
            if not match:
                conv.update_workflow_data(
                    self.db, conversation, {"pending_clarification": "awaiting_product_choice"}
                )
                return AgentReply(
                    "Which product would you like to add to cart? You can say a flavour and size."
                )
            hint = extract_variant_hint(text)
            if not hint and normalize_text(str(match["product_name"])) in normalize_text(
                str(ctx.get("last_product_name") or "")
            ):
                hint = ctx.get("last_variant_name")
            selections = [
                CartSelection(
                    query=match["product_name"],
                    quantity=1,
                    variant_hint=hint,
                )
            ]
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
            elif "Did you mean" in exc.message:
                conv.update_workflow_data(
                    self.db,
                    conversation,
                    {"pending_clarification": "awaiting_product_choice"},
                )
            raise

    def _cart_reference(self, conversation: Conversation, items, ref: str) -> str:
        if (ref or "").strip():
            return ref
        workflow = conversation.workflow_data or {}
        if workflow.get("last_product_name"):
            last = str(workflow["last_product_name"])
            if workflow.get("last_variant_name"):
                last = f"{last} {workflow['last_variant_name']}"
            return last
        if len(items) == 1:
            return items[0].product_name
        return ""

    def _tool_change_cart_item(self, conversation, customer, args, text) -> AgentReply:
        self._ensure_ordering_open()
        cart = get_active_cart(self.db, customer.id, self.business.id, create=False)
        if cart is None:
            return AgentReply("Your cart is empty, so there's nothing to change.")
        existing = cart_items(self.db, cart.id)
        target, ambiguous = self._cart_match(existing, args.from_query)
        if target is None and ambiguous:
            return AgentReply(self._ambiguous_cart_reply(ambiguous))
        if target is None:
            return AgentReply(f"I couldn't find '{args.from_query}' in your cart.")
        try:
            variant, product = self._resolve_variant(args.to_query, None)
        except InvalidInput as exc:
            if "Which size of" in exc.message:
                conv.update_workflow_data(
                    self.db,
                    conversation,
                    {
                        "last_product_name": args.to_query,
                        "pending_clarification": "awaiting_variant",
                    },
                )
            raise
        replace_item(
            self.db,
            cart,
            target.variant_id,
            variant.id,
            args.quantity,
            self.setting,
        )
        conv.update_workflow_data(
            self.db,
            conversation,
            {
                "last_product_name": product.name,
                "last_variant_name": variant.name,
                "pending_clarification": None,
            },
        )
        return AgentReply(
            f"Changed {target.product_name} to {args.quantity} × {product.name} "
            f"({variant.name}). Say 'checkout' when you're ready."
        )

    def _tool_set_cart_quantity(self, conversation, customer, args, text) -> AgentReply:
        cart = get_active_cart(self.db, customer.id, self.business.id, create=False)
        if cart is None:
            return AgentReply("Your cart is empty.")
        items = cart_items(self.db, cart.id)
        ref = self._cart_reference(conversation, items, args.variant_ref)
        item, ambiguous = self._cart_match(items, ref)
        if item is None and ambiguous:
            return AgentReply(self._ambiguous_cart_reply(ambiguous))
        if item is None:
            return AgentReply("I couldn't find that item in your cart.")
        set_quantity(self.db, cart, item.variant_id, args.quantity, self.setting)
        label = f"{item.product_name} ({item.variant_name})"
        return AgentReply(
            f"Updated {label} to {args.quantity}."
            if args.quantity
            else f"Removed {label} from your cart."
        )

    def _tool_adjust_cart_quantity(self, conversation, customer, args, text) -> AgentReply:
        cart = get_active_cart(self.db, customer.id, self.business.id, create=False)
        if cart is None:
            return AgentReply("Your cart is empty.")
        items = cart_items(self.db, cart.id)
        ref = self._cart_reference(conversation, items, args.variant_ref)
        item, ambiguous = self._cart_match(items, ref)
        if item is None and ambiguous:
            return AgentReply(self._ambiguous_cart_reply(ambiguous))
        if item is None:
            return AgentReply("I couldn't find that item in your cart.")
        if args.delta == 0:
            return AgentReply("The quantity is unchanged.")
        updated = adjust_quantity(
            self.db, cart, item.variant_id, args.delta, self.setting
        )
        label = f"{item.product_name} ({item.variant_name})"
        if updated is None:
            return AgentReply(f"Removed {label} from your cart.")
        return AgentReply(f"Updated {label} to {updated.quantity}.")

    def _tool_remove_cart_item(self, conversation, customer, args, text) -> AgentReply:
        cart = get_active_cart(self.db, customer.id, self.business.id, create=False)
        if cart is None:
            return AgentReply("Your cart is empty.")
        items = cart_items(self.db, cart.id)
        ref = self._cart_reference(conversation, items, args.variant_ref)
        item, ambiguous = self._cart_match(items, ref)
        if item is None and ambiguous:
            return AgentReply(self._ambiguous_cart_reply(ambiguous))
        if item is None:
            return AgentReply("I couldn't find that item in your cart.")
        label = f"{item.product_name} ({item.variant_name})"
        remove_item(self.db, cart, item.variant_id)
        return AgentReply(f"Removed {label} from your cart.")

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
        supplied = (args.text or text or "").strip()
        reuse = bool(
            re.search(
                r"\b(same as last time|previous address|last address|usual address|"
                r"saved address|use (?:my )?saved|my old address)\b",
                supplied,
                re.IGNORECASE,
            )
        )
        if reuse:
            saved = latest_saved_address(self.db, self.business.id, customer.id)
            if saved is None:
                conv.update_workflow_data(
                    self.db,
                    conversation,
                    {"pending_clarification": "awaiting_address"},
                )
                conv.transition(self.db, conversation, conv.COLLECTING_ADDRESS, force=True)
                return AgentReply(
                    "I don't have a saved delivery address for you yet. Please send your "
                    "address as: name, house/street, area, city, PIN code."
                )
            draft = address_to_dict(saved)
            draft["confirmed"] = True
            conv.update_workflow_data(
                self.db,
                conversation,
                {
                    "address_draft": draft,
                    "delivery_method": "delivery",
                    "pending_clarification": "awaiting_checkout",
                },
            )
            conv.transition(self.db, conversation, conv.REVIEWING_CART, force=True)
            return AgentReply(
                "Using your saved delivery address:\n"
                + format_address(draft)
                + "\nSay 'checkout' when you're ready, or send a corrected address."
            )

        confirming = bool(
            previous.get("line1")
            and re.search(
                r"(?i)^(?:yes|yeah|yep|ok|okay|correct|right|confirm)\b|"
                r"\b(confirm|looks good|that's right|that is right)\b",
                supplied,
            )
        )
        if confirming:
            draft = dict(previous)
        else:
            draft, changed = apply_address_correction(supplied, previous)
            if not changed:
                default_name = (
                    customer.verified_name or customer.display_name or ""
                ).strip() or None
                draft = parse_address_text(
                    supplied,
                    previous,
                    default_name=default_name,
                )
            phone_digits = re.sub(r"\D", "", customer.phone_number or "")
            if not draft.get("contact_number") and len(phone_digits) >= 7:
                draft["contact_number"] = phone_digits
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
        if find_zone(self.setting, draft) is None:
            conv.update_workflow_data(
                self.db,
                conversation,
                {"address_draft": draft, "pending_clarification": "awaiting_address"},
            )
            conv.transition(self.db, conversation, conv.COLLECTING_ADDRESS, force=True)
            return AgentReply(
                "Sorry, we do not currently deliver to that area. Please send a different "
                "address, or choose pickup."
            )
        conv.update_workflow_data(
            self.db, conversation, {"address_draft": draft, "delivery_method": "delivery"}
        )
        conv.transition(self.db, conversation, conv.REVIEWING_CART, force=True)
        if confirming:
            remember_address(self.db, self.business.id, customer.id, draft)
            conv.update_workflow_data(
                self.db, conversation, {"pending_clarification": "awaiting_checkout"}
            )
            return AgentReply(
                "Address confirmed and saved. Say 'checkout' when you're ready to review "
                "your order."
            )
        conv.update_workflow_data(
            self.db, conversation, {"pending_clarification": "awaiting_address_confirmation"}
        )
        return AgentReply(
            "Got it — delivery to:\n"
            + format_address(draft)
            + "\nIs that correct? Reply 'yes, confirm address' or send a corrected address."
        )

    def _pending_checkout(self, customer: Customer, conversation: Conversation) -> Checkout | None:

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

    def _tool_list_my_orders(self, conversation, customer, args, text) -> AgentReply:
        recent = [order for order in orders.list_orders(self.db, customer, limit=8)]
        if not recent:
            return AgentReply(
                "You don't have any confirmed orders yet. Tell me what you'd like and "
                "I can help you order."
            )
        lines = ["Your recent orders:"]
        for order in recent[:5]:
            lines.append(
                f"• *{order.order_number}* — {order.status.replace('_', ' ').title()}, "
                f"{format_money(order.total_minor, order.currency)}"
            )
        lines.append("Say 'order status' with an order number for details.")
        return AgentReply("\n".join(lines))

    def _tool_cancel_my_order(self, conversation, customer, args, text) -> AgentReply:
        try:
            order = (
                orders.get_order_by_number(self.db, customer, args.order_number)
                if args.order_number
                else orders.latest_order(self.db, customer)
            )
            if order is None:
                return AgentReply("I couldn't find a confirmed order to cancel.")
            order = orders.cancel_order_by_customer(self.db, order, customer)
        except AppError as exc:
            return AgentReply(exc.message)
        return AgentReply(
            f"Order *{order.order_number}* has been cancelled. No payment was taken in "
            "chat. If you'd like to order something else, I'm here."
        )

    def _tool_reorder_last_order(self, conversation, customer, args, text) -> AgentReply:
        self._ensure_ordering_open()
        previous = orders.latest_order(self.db, customer)
        if previous is not None and previous.status == "CANCELLED":
            previous = next(
                (
                    order
                    for order in orders.list_orders(self.db, customer, limit=20)
                    if order.status != "CANCELLED"
                ),
                None,
            )
        if previous is None:
            return AgentReply(
                "I couldn't find a previous order to repeat. Tell me what you'd like "
                "and I'll add it to your cart."
            )
        items = orders.order_items(self.db, previous.id)
        if not items:
            return AgentReply(
                f"Order {previous.order_number} has no items I can repeat. "
                "Tell me what you'd like instead."
            )
        if args.replace:
            cart = get_active_cart(self.db, customer.id, self.business.id, create=False)
            if cart is not None:
                clear_cart(self.db, cart)
        from backend.app.ai.tools.registry import CartSelection

        selections: list[Any] = []
        skipped: list[str] = []
        for item in items:
            hint = (item.size_label or item.variant_name or "").strip() or None
            try:
                variant, product = self._resolve_variant(item.product_name, hint)
            except InvalidInput:
                skipped.append(item.product_name)
                continue
            selections.append(
                CartSelection(
                    query=product.name,
                    quantity=max(1, min(20, int(item.quantity))),
                    variant_hint=variant.name,
                )
            )
        if not selections:
            return AgentReply(
                "The items from your last order are no longer available. "
                "Ask for our flavours to see what's in stock."
            )
        try:
            added = self._perform_add(customer, conversation, selections)
        except InvalidInput as exc:
            return AgentReply(exc.message)
        prefix = f"Repeating order *{previous.order_number}*. "
        suffix = (
            " I skipped: " + ", ".join(sorted(set(skipped))) + " (no longer available)."
            if skipped
            else ""
        )
        return AgentReply(prefix + added + suffix)

    def _tool_get_popular_products(self, conversation, customer, args, text) -> AgentReply:
        ranked = orders.popular_products(self.db, self.business.id, limit=args.limit)
        if ranked:
            lines = ["Customer favourites right now:"]
            for row in ranked:
                product = next(
                    (
                        item
                        for item in list_products(
                            self.db, self.business.id, query=str(row["product_name"]), limit=5
                        )
                        if item.name.lower() == str(row["product_name"]).lower()
                    ),
                    None,
                )
                price = (
                    f" — from {format_money(min(v.price_minor for v in product.variants), self.setting.currency)}"
                    if product is not None and product.variants
                    else ""
                )
                lines.append(f"• {row['product_name']}{price}")
            lines.append("Say a flavour and size to add one to your cart.")
            return AgentReply("\n".join(lines))
        products = list_products(self.db, self.business.id, limit=max(1, min(args.limit, 5)))
        if not products:
            return AgentReply("Our menu is being updated. Please check back shortly.")
        lines = ["Popular picks from our menu:"]
        for product in products:
            lines.append(
                "• "
                + product_summary(
                    product, list(product.variants), self.setting.currency
                ).replace("\n", " ")
            )
        lines.append("Tell me which one you'd like.")
        return AgentReply("\n".join(lines))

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
