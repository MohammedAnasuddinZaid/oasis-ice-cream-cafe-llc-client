"""The Oasis booking conversation.

One warm, human-sounding flow handles language, name, location, headcount, date
and time, then hands the request to dispatch. Business state always wins: the
assistant only promises what a driver or an admin has actually confirmed.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.ai.provider import AIProvider
from backend.app.bookings import service as bookings
from backend.app.bookings.i18n import (
    LANGUAGE_NAMES,
    MESSAGES,
    format_date_human,
    normalize_language,
    slot_message,
    t,
)
from backend.app.bookings.location import assess_location, maps_link
from backend.app.bookings.parsing import (
    SUPPORTED_LANGUAGES,
    asks_booking_status,
    change_target,
    detect_language,
    is_greeting,
    is_no,
    is_social_acknowledgement,
    is_yes,
    normalize_digits,
    parse_clock_label,
    parse_date_detail,
    parse_headcount,
    parse_location_input,
    parse_name,
    parse_time_slot,
    wants_cancel,
    wants_change,
    wants_human,
    wants_new_booking,
    wants_reschedule,
    wants_resend,
)
from backend.app.catalog.service import get_business, get_business_settings
from backend.app.conversations import service as conv
from backend.app.db.models.conversation import Conversation, Message
from backend.app.db.models.customer import Customer
from backend.app.knowledge.gaps import record_gap
from backend.app.knowledge.service import company_answer, search_faq
from backend.app.whatsapp.schemas import ReplyButton

logger = logging.getLogger(__name__)

STAGE_LANGUAGE = "language"
STAGE_NAME = "name"
STAGE_LOCATION = "location"
STAGE_CONFIRM_LOCATION = "confirm_location"
STAGE_HEADCOUNT = "headcount"
STAGE_DATE = "date"
STAGE_TIME = "time"
STAGE_REVIEW = "review"
STAGE_DONE = "done"
STAGE_CANCEL_CONFIRM = "cancel_confirm"
STAGE_RESCHEDULE_DATE = "reschedule_date"
STAGE_RESCHEDULE_TIME = "reschedule_time"

_PRICE_WORDS = (
    "price",
    "cost",
    "how much",
    "rate",
    "charge",
    "سعر",
    "كم",
    "قیمت",
    "कीमत",
    "விலை",
    "দাম",
    "presyo",
    "magkano",
)
_AREA_WORDS = (
    "area",
    "areas",
    "where do you",
    "coverage",
    "cover",
    "deliver to",
    "serve",
    "منطقة",
    "مناطق",
    "علاقہ",
    "इलाका",
    "സ്ഥല",
    "பகுதி",
    "এলাকা",
    "lugar",
)

_FIELD_SUMMARY_KEYS = {
    "name": "summary_name",
    "location": "summary_location",
    "headcount": "summary_headcount",
    "date": "summary_date",
    "time": "summary_time",
}

# Short conversational fillers that must not be mistaken for a place or a change.
_NON_PLACE_STARTS = (
    "thanks", "thank", "ok", "okay", "great", "lovely", "perfect", "nice",
    "good", "cool", "sounds", "bye", "see", "yes", "no", "sure", "hello",
    "hi", "hey", "please", "sorry", "wow", "awesome", "amazing", "cheers",
    "oh", "ohh", "ooh", "ah", "aw", "aww",
)


@dataclass
class AgentReply:
    text: str
    buttons: list[ReplyButton] = field(default_factory=list)


def _today(timezone: str) -> date:
    try:
        return datetime.now(ZoneInfo(timezone or "Asia/Dubai")).date()
    except (KeyError, ValueError):
        return date.today()


def _contains(text: str, words: tuple[str, ...]) -> bool:
    lowered = (text or "").lower()
    return any(word in lowered for word in words)


_LANGUAGE_CHANGE_TRIGGER_RE = re.compile(
    r"\b(?:change|switch|use|speak|talk|reply|respond|prefer|choose|select"
    r"|language|write|translate)\b",
    re.IGNORECASE,
)


def _language_change_target(text: str) -> str | None:
    """Return the language the customer asked to switch to, if any.

    Handles natural mid-chat requests such as "change to 2", "switch to
    Arabic", "reply in Urdu" and a bare language name. A bare number is
    deliberately *not* treated as a language change outside the language
    picker, because "1" is a perfectly valid headcount.
    """
    lowered = " ".join((text or "").lower().split())
    if not lowered:
        return None
    code = detect_language(lowered)
    digit_code = None
    match = re.search(r"\b([1-8])\b", normalize_digits(lowered))
    if match:
        digit_code = SUPPORTED_LANGUAGES[int(match.group(1)) - 1]
    if code is None and digit_code is None:
        return None
    if _LANGUAGE_CHANGE_TRIGGER_RE.search(lowered):
        return digit_code or code
    # A single language word on its own is a clear choice, e.g. "Arabic".
    if len(re.findall(r"[^\W\d_]+", lowered)) == 1:
        return code
    return None


def _is_language_change_request(text: str) -> bool:
    if _language_change_target(text):
        return True
    lowered = (text or "").lower()
    return any(
        phrase in lowered
        for phrase in (
            "change language",
            "switch language",
            "another language",
            "different language",
        )
    )


class BookingAgent:
    def __init__(self, db: Session, ai_provider: AIProvider, settings) -> None:
        self.db = db
        self.settings = settings
        self.provider = ai_provider
        self.business = get_business(db)
        assert self.business is not None
        self.setting = get_business_settings(db, self.business.id)
        self.timezone = self.business.timezone or "Asia/Dubai"

    # ------------------------------------------------------------------ state

    def _flow(self, conversation: Conversation) -> dict[str, Any]:
        data = dict(conversation.workflow_data or {})
        flow = dict(data.get("booking") or {})
        flow.setdefault("stage", STAGE_LANGUAGE)
        flow.setdefault("language", "")
        flow.setdefault("name", "")
        flow.setdefault("location", {})
        flow.setdefault("headcount", 0)
        flow.setdefault("date", "")
        flow.setdefault("time", "")
        return flow

    def _save(self, conversation: Conversation, flow: dict[str, Any]) -> None:
        data = dict(conversation.workflow_data or {})
        data["booking"] = flow
        conv.update_workflow_data(self.db, conversation, data)

    def _stage(self, conversation: Conversation) -> str:
        return str(self._flow(conversation).get("stage") or STAGE_LANGUAGE)

    def _language(self, conversation: Conversation) -> str:
        flow = self._flow(conversation)
        return normalize_language(str(flow.get("language") or "en"))

    # ------------------------------------------------------------- entry point

    def handle(
        self,
        conversation: Conversation,
        raw_text: str,
        *,
        interactive_id: str | None = None,
        location: dict[str, Any] | None = None,
    ) -> AgentReply:
        text = (raw_text or "").strip()
        customer = self.db.get(Customer, conversation.customer_id)
        if customer is None:
            return AgentReply("I could not find your chat record. Could you send a message again?")

        flow = self._flow(conversation)
        stage = str(flow.get("stage") or STAGE_LANGUAGE)

        if interactive_id:
            lowered = interactive_id.lower()
            if any(token in lowered for token in ("yes", "confirm", "accept")):
                text = "yes"
            elif any(token in lowered for token in ("no", "cancel", "reject")):
                text = "no"

        # A pending hand-off pauses the booking flow: the human team owns the chat
        # until the customer asks to resume. Never talk over a real person.
        if conversation.handoff_status == "PENDING":
            lang = normalize_language(str(flow.get("language") or "en"))
            if wants_cancel(text) or re.search(
                r"\b(cancel|start over|resume|continue)\b", text, re.IGNORECASE
            ):
                conv.resolve_handoff(self.db, conversation)
                self._save(conversation, flow)
                return AgentReply(t(lang, "handoff_resume"))
            return AgentReply(t(lang, "handoff_pending"))

        # "Can a real person help me?" is an escalation, not a booking answer.
        if wants_human(text):
            return self._start_handoff(conversation, flow, text)

        # The customer can switch languages at any point without losing the draft.
        if stage != STAGE_LANGUAGE:
            target = _language_change_target(text)
            if target:
                return self._switch_language(conversation, flow, target)
            if _is_language_change_request(text):
                flow["stage"] = STAGE_LANGUAGE
                flow["language"] = ""
                self._save(conversation, flow)
                return self._ask_language(conversation, flow)

        # Anything can be changed naturally at any point — during the draft or
        # long after a booking was confirmed. No commands required.
        if stage != STAGE_LANGUAGE and not wants_cancel(text) and not wants_new_booking(text):
            adjusted = self._handle_adjustment(conversation, flow, text, customer, location)
            if adjusted is not None:
                return adjusted

        # Known questions are answered first, then the current step is repeated.
        if self._should_answer_question(stage, text):
            return self._answer_question(conversation, flow, text)

        if stage == STAGE_LANGUAGE:
            return self._handle_language(conversation, flow, text, customer)
        if stage == STAGE_NAME:
            return self._handle_name(conversation, flow, text, customer)
        if stage == STAGE_LOCATION:
            return self._handle_location(conversation, flow, text, location)
        if stage == STAGE_CONFIRM_LOCATION:
            return self._handle_location_confirmation(conversation, flow, text, location)
        if stage == STAGE_HEADCOUNT:
            return self._handle_headcount(conversation, flow, text)
        if stage == STAGE_DATE:
            return self._handle_date(conversation, flow, text)
        if stage == STAGE_TIME:
            return self._handle_time(conversation, flow, text)
        if stage == STAGE_REVIEW:
            return self._handle_review(conversation, flow, text, customer)
        if stage == STAGE_CANCEL_CONFIRM:
            return self._handle_cancel_confirm(conversation, flow, text)
        if stage == STAGE_RESCHEDULE_DATE:
            return self._handle_reschedule_date(conversation, flow, text)
        if stage == STAGE_RESCHEDULE_TIME:
            return self._handle_reschedule_time(conversation, flow, text)
        return self._handle_done(conversation, flow, text, customer, location)

    # --------------------------------------------------------------- handoff

    def _start_handoff(
        self, conversation: Conversation, flow: dict[str, Any], text: str
    ) -> AgentReply:
        """Record a genuine request for a person so a human can take over."""
        lang = normalize_language(str(flow.get("language") or "en"))
        try:
            conv.start_handoff(
                self.db,
                conversation,
                reason=(text or "customer requested a person")[:300],
            )
        except Exception:  # never drop a customer request because a write failed
            logger.warning("booking_handoff_failed")
            self.db.rollback()
        return AgentReply(t(lang, "fallback_handoff"))

    # ---------------------------------------------------------------- language

    def _ask_language(self, conversation: Conversation, flow: dict[str, Any]) -> AgentReply:
        from backend.app.bookings.i18n import LANGUAGE_MENU

        self._save(conversation, flow)
        return AgentReply(t("en", "language_prompt", menu=LANGUAGE_MENU))

    def _handle_language(
        self,
        conversation: Conversation,
        flow: dict[str, Any],
        text: str,
        customer: Customer,
    ) -> AgentReply:
        code = _language_change_target(text) or detect_language(text)
        if not code:
            # A greeting always gets the language picker, never a form.
            if not flow.get("language"):
                return self._ask_language(conversation, flow)
            return self._ask_language(conversation, flow)

        flow["language"] = code
        flow["stage"] = STAGE_NAME
        self._save(conversation, flow)
        label = LANGUAGE_NAMES.get(code, "English")
        set_text = str(MESSAGES[code]["language_set"]).replace("{language}", label)
        return AgentReply(set_text + "\n\n" + t(code, "ask_name"))

    def _switch_language(
        self,
        conversation: Conversation,
        flow: dict[str, Any],
        code: str,
    ) -> AgentReply:
        """Change language mid-draft and repeat the current step in it."""
        flow["language"] = code
        self._save(conversation, flow)
        label = LANGUAGE_NAMES.get(code, "English")
        changed = str(MESSAGES[code]["language_changed"]).replace("{language}", label)
        prompt = self._current_prompt(conversation, flow, code)
        if prompt and flow.get("stage") == STAGE_REVIEW:
            prompt += "\n\n" + t(code, "confirm_yes_hint")
        return AgentReply(changed + ("\n\n" + prompt if prompt else ""))

    # -------------------------------------------------------------------- name

    def _handle_name(
        self,
        conversation: Conversation,
        flow: dict[str, Any],
        text: str,
        customer: Customer,
    ) -> AgentReply:
        lang = normalize_language(str(flow.get("language") or "en"))
        name = parse_name(text)
        if not name:
            return AgentReply(t(lang, "name_invalid"))
        flow["name"] = name
        flow["stage"] = STAGE_LOCATION
        self._save(conversation, flow)
        customer.verified_name = name
        customer.display_name = name
        customer.registration_status = "REGISTERED"
        self.db.commit()
        return AgentReply(
            t(lang, "name_thanks", name=name) + "\n\n" + t(lang, "ask_location")
        )

    # -------------------------------------------------------------- adjustments

    def _handle_adjustment(
        self,
        conversation: Conversation,
        flow: dict[str, Any],
        text: str,
        customer: Customer,
        location: dict[str, Any] | None,
    ) -> AgentReply | None:
        """Apply a natural mid-conversation or post-booking correction.

        Returns None when the message is not a correction, so the normal stage
        handler can treat it as an answer.
        """
        stage = str(flow.get("stage") or STAGE_LANGUAGE)
        if stage in (STAGE_CANCEL_CONFIRM, STAGE_RESCHEDULE_DATE, STAGE_RESCHEDULE_TIME):
            return None
        # Never let a thank-you/bye mutate the draft or an existing booking.
        if is_social_acknowledgement(text):
            return None

        pending = str(flow.get("change_pending") or "")
        intent = wants_change(text) or bool(pending)
        if not intent:
            return None

        lang = normalize_language(str(flow.get("language") or "en"))
        target = pending or change_target(text)
        changes, location_change, location_error = self._extract_changes(
            text, location, target, intent
        )
        if location_change:
            changes["location"] = location_change
        if location_error == "outside":
            return AgentReply(
                t(lang, "location_outside_uae") + "\n\n" + t(lang, "ask_location_again")
            )
        if location_error == "unknown":
            return AgentReply(t(lang, "ask_location_again"))

        if not changes:
            if target:
                return self._ask_for_change(conversation, flow, target)
            return None

        # The customer named a field to change but supplied only the other value
        # ("change the address and make it 20 guests"). Apply what we understood
        # and ask for the missing one instead of guessing an address.
        pending_location = (
            target == "location" and "location" not in changes and not location_change
        )
        if stage == STAGE_DONE:
            reply = self._apply_booking_changes(conversation, flow, customer, changes)
        else:
            reply = self._apply_draft_changes(conversation, flow, customer, changes)
        if pending_location:
            flow["change_pending"] = "location"
            self._save(conversation, flow)
            reply = AgentReply(reply.text + "\n\n" + t(lang, "ask_location"))
        return reply

    def _extract_changes(
        self,
        text: str,
        location: dict[str, Any] | None,
        target: str | None,
        intent: bool,
    ) -> tuple[dict[str, Any], dict[str, Any] | None, str | None]:
        """Pull the new values out of a correction sentence."""
        if not intent and not target:
            return {}, None, None

        changes: dict[str, Any] = {}
        people_words = bool(
            re.search(
                r"\b(?:people|guests?|persons?|pax|of us|headcount)\b",
                text,
                flags=re.IGNORECASE,
            )
        )
        slot = parse_time_slot(text)
        clock = parse_clock_label(text)
        date_result = parse_date_detail(text, _today(self.timezone))
        headcount = parse_headcount(text)

        if target == "name" or re.search(
            r"\b(?:call me|my name|name is|name to)\b", text, flags=re.IGNORECASE
        ):
            candidate = parse_name(text)
            if candidate:
                changes["name"] = candidate

        if slot and (target in (None, "time") or intent):
            changes["time"] = slot
            if clock:
                changes["requested_time"] = clock
        if date_result.value and (target in (None, "date") or intent):
            changes["date"] = date_result.value
        # A guest count can accompany a location change ("move it to Al Barsha and
        # make it 20 guests"). Only the name is exclusive.
        if (
            headcount is not None
            and target != "name"
            and (
                target == "headcount"
                or people_words
                or (slot is None and not date_result.value)
            )
            and "date" not in changes
        ):
            changes["headcount"] = headcount

        wants_location = (
            target == "location"
            or bool(location)
            or bool(parse_location_input(text).maps_url)
        )
        if wants_location:
            value = self._clean_location_value(text)
            if value or location:
                address, lat, lng, maps_url = self._location_from_turn(value, location)
                if address or lat is not None:
                    result = assess_location(
                        text=address,
                        zones=list(self.setting.delivery_zones or []),
                        lat=lat,
                        lng=lng,
                        maps_url=maps_url,
                        allow_network=self.settings.app_env != "test",
                    )
                    if result.status == "OUTSIDE_UAE":
                        return {}, None, "outside"
                    if result.status == "UNKNOWN" or not result.address_text:
                        return {}, None, "unknown"
                    return changes, {
                        "address_text": result.address_text[:1000],
                        "lat": result.lat,
                        "lng": result.lng,
                        "maps_url": result.maps_url or maps_link(result.lat, result.lng),
                        "area": result.area,
                        "serviceability": result.status,
                        "source": result.source,
                    }, None

        return changes, None, None

    def _clean_location_value(self, text: str) -> str:
        if is_social_acknowledgement(text):
            return ""
        value = " ".join((text or "").split())
        if not value:
            return ""
        patterns = (
            r"^(?:please\s+)?(?:change|update|edit|modify|correct|fix|move)\s+"
            r"(?:my\s+|the\s+)?(?:location|address|place|venue)\s*(?:to|is|as|:)?\s*",
            r"^(?:actually|instead|wait|sorry|no|ok(?:ay)?|well|so|and)[,\s]+",
            r"^(?:the\s+)?(?:location|address|place|venue)\s+(?:is|should be|to)\s+",
            r"^(?:move\s+it\s+to|change\s+it\s+to)\s+",
            r"^(?:change|update)\s+(?:it\s+)?to\s+",
            r"^(?:wrong|not right)\b[,\s]*(?:it'?s|its|it is)?\s*",
        )
        for pattern in patterns:
            value = re.sub(pattern, "", value, flags=re.IGNORECASE).strip(" ,.-")
        value = re.sub(
            r"\s+(?:please|thanks|thank you|ok(?:ay)?|right|correct|works?|work|good|fine)"
            r"\s*[?.!]*$",
            "",
            value,
            flags=re.IGNORECASE,
        ).strip(" ,.-")
        # Drop a guest-count clause that rode along with the change
        # ("...and make it 20 guests") so the address itself stays clean.
        value = re.sub(
            r"\b(?:and\s+)?(?:make it|make that|it'?s|its)\s+\d{1,4}\b.*$",
            "",
            value,
            flags=re.IGNORECASE,
        ).strip()
        value = re.sub(
            r"\b\d{1,4}\s*(?:people|guests?|persons?|pax|of us|members?|adults?|kids?|children)"
            r"\b.*$",
            "",
            value,
            flags=re.IGNORECASE,
        ).strip()
        value = re.sub(r"[\s,]*(?:and|with|for)\s*$", "", value, flags=re.IGNORECASE).strip(" ,.-")
        return value

    def _ask_for_change(
        self, conversation: Conversation, flow: dict[str, Any], target: str
    ) -> AgentReply:
        lang = normalize_language(str(flow.get("language") or "en"))
        flow["change_pending"] = target
        self._save(conversation, flow)
        prompts = {
            "name": t(lang, "ask_name"),
            "location": t(lang, "ask_location"),
            "headcount": t(lang, "ask_headcount"),
            "date": t(lang, "ask_date"),
            "time": t(lang, "ask_time", slots=slot_message(lang)),
        }
        return AgentReply(prompts.get(target, t(lang, "change_what")))

    def _apply_draft_changes(
        self,
        conversation: Conversation,
        flow: dict[str, Any],
        customer: Customer,
        changes: dict[str, Any],
    ) -> AgentReply:
        lang = normalize_language(str(flow.get("language") or "en"))
        flow.pop("change_pending", None)
        for field_name, value in changes.items():
            flow[field_name] = value
        if "time" in changes and "requested_time" not in changes:
            flow.pop("requested_time", None)

        if changes.get("name"):
            customer.verified_name = str(changes["name"])
            customer.display_name = str(changes["name"])
            customer.registration_status = "REGISTERED"
            self.db.commit()

        missing = self._missing_fields(flow)
        if not missing:
            flow["stage"] = STAGE_REVIEW
            self._save(conversation, flow)
            return AgentReply(
                t(lang, "change_applied", fields=self._fields_label(lang, changes))
                + "\n\n"
                + self._review_text(flow)
                + "\n\n"
                + t(lang, "confirm_yes_hint")
            )

        stage = self._stage_for_field(missing[0])
        flow["stage"] = stage
        self._save(conversation, flow)
        return AgentReply(
            t(lang, "change_applied", fields=self._fields_label(lang, changes))
            + "\n\n"
            + self._prompt_for_stage(stage, lang)
        )

    def _apply_booking_changes(
        self,
        conversation: Conversation,
        flow: dict[str, Any],
        customer: Customer,
        changes: dict[str, Any],
    ) -> AgentReply:
        lang = normalize_language(str(flow.get("language") or "en"))
        booking = self._latest_or_active(conversation)
        flow.pop("change_pending", None)
        if booking is None:
            flow["stage"] = STAGE_DONE
            self._save(conversation, flow)
            return AgentReply(t(lang, "booking_not_found"))
        try:
            outcome = bookings.update_booking_details(
                self.db,
                self.settings,
                booking,
                customer_name=changes.get("name"),
                headcount=changes.get("headcount"),
                location=changes.get("location"),
                event_date=changes.get("date"),
                time_slot=changes.get("time"),
                actor_type="customer",
                actor_id=conversation.customer_id,
            )
        except bookings.InvalidInput:
            flow["stage"] = STAGE_DONE
            self._save(conversation, flow)
            return AgentReply(t(lang, "booking_not_found"))

        updated = outcome.booking
        for field_name in ("name", "headcount", "date", "time", "location"):
            if field_name in changes:
                flow[field_name] = changes[field_name]
        if "time" in changes:
            if "requested_time" in changes:
                flow["requested_time"] = changes["requested_time"]
            else:
                flow.pop("requested_time", None)
        flow["stage"] = STAGE_DONE
        flow["booking_id"] = updated.id
        self._save(conversation, flow)

        lead = t(lang, "change_applied", fields=self._fields_label(lang, changes))
        if updated.status == bookings.CONFIRMED:
            return AgentReply(lead + "\n\n" + self._status_text(updated, lang))
        if updated.status in (
            bookings.OFFERED,
            bookings.AWAITING_CUSTOMER,
            bookings.PENDING_DISPATCH,
        ) and not updated.needs_intervention:
            return AgentReply(lead + "\n\n" + t(lang, "change_checking_drivers"))
        return AgentReply(
            lead
            + "\n\n"
            + t(
                lang,
                "submitted_no_driver",
                name=updated.customer_name,
                date=format_date_human(updated.event_date, lang),
                time=_slot_label(lang, updated.time_slot),
            )
        )

    def _missing_fields(self, flow: dict[str, Any]) -> list[str]:
        missing: list[str] = []
        if not flow.get("name"):
            missing.append("name")
        if not (flow.get("location") or {}).get("address_text"):
            missing.append("location")
        if not flow.get("headcount"):
            missing.append("headcount")
        if not flow.get("date"):
            missing.append("date")
        if not flow.get("time"):
            missing.append("time")
        return missing

    def _stage_for_field(self, field: str) -> str:
        return {
            "name": STAGE_NAME,
            "location": STAGE_LOCATION,
            "headcount": STAGE_HEADCOUNT,
            "date": STAGE_DATE,
            "time": STAGE_TIME,
        }.get(field, STAGE_REVIEW)

    def _prompt_for_stage(self, stage: str, lang: str) -> str:
        prompts = {
            STAGE_NAME: t(lang, "ask_name"),
            STAGE_LOCATION: t(lang, "ask_location"),
            STAGE_HEADCOUNT: t(lang, "ask_headcount"),
            STAGE_DATE: t(lang, "ask_date"),
            STAGE_TIME: t(lang, "ask_time", slots=slot_message(lang)),
        }
        return prompts.get(stage, "")

    def _fields_label(self, lang: str, changes: dict[str, Any]) -> str:
        labels: list[str] = []
        for field_name in changes:
            key = _FIELD_SUMMARY_KEYS.get(field_name)
            if not key:
                continue
            label = t(lang, key)
            if lang == "en":
                label = label.lower()
            labels.append(label)
        return ", ".join(labels)

    def _looks_like_place(self, text: str) -> bool:
        cleaned = (text or "").strip().rstrip("?.!، ")
        if not cleaned:
            return False
        if is_social_acknowledgement(cleaned):
            return False
        words = cleaned.split()
        if len(words) < 2:
            return False
        first = words[0].lower()
        if first in _NON_PLACE_STARTS:
            return False
        if _contains(cleaned, _PRICE_WORDS + _AREA_WORDS):
            return False
        if _has_question_shape(cleaned) and not re.search(r"\d", cleaned):
            # "where is the venue?" is a question; "Jumeirah Burj Al Arab works?"
            # names a place, so only reject a genuine question opener.
            if first in ("what", "where", "when", "why", "how", "who", "which", "do", "can", "is", "are"):
                return False
        return True

    # ---------------------------------------------------------------- location

    def _location_from_turn(
        self, text: str, location: dict[str, Any] | None
    ) -> tuple[str, float | None, float | None, str | None]:
        lat = location.get("latitude") if location else None
        lng = location.get("longitude") if location else None
        address = str(location.get("address") or location.get("name") or "") if location else ""
        maps_url = None
        if not text and not address:
            text = ""
        if lat is None or lng is None:
            parsed = parse_location_input(text)
            lat, lng, maps_url = parsed.lat, parsed.lng, parsed.maps_url
            if address and parsed.text:
                address = f"{address}, {parsed.text}"
            elif parsed.text:
                address = parsed.text
        else:
            maps_url = maps_link(float(lat), float(lng))
        return (address or text).strip(), _as_float(lat), _as_float(lng), maps_url

    def _handle_location(
        self,
        conversation: Conversation,
        flow: dict[str, Any],
        text: str,
        location: dict[str, Any] | None,
    ) -> AgentReply:
        lang = normalize_language(str(flow.get("language") or "en"))
        text = self._clean_location_value(text)
        # A bare "yes"/"no"/window number is never an address. Without this
        # guard a rejected placeholder pin followed by "yes" was saved as the
        # address literally ("we'll bring the van to: yes").
        if location is None and not parse_location_input(text).maps_url:
            if is_yes(text) or is_no(text) or re.fullmatch(r"\d{1,2}", text.strip()):
                return AgentReply(t(lang, "ask_location_again"))
        address, lat, lng, maps_url = self._location_from_turn(text, location)
        if not address and lat is None:
            return AgentReply(t(lang, "ask_location_again"))

        result = assess_location(
            text=address,
            zones=list(self.setting.delivery_zones or []),
            lat=lat,
            lng=lng,
            maps_url=maps_url,
            allow_network=self.settings.app_env != "test",
        )
        if result.status == "OUTSIDE_UAE":
            return AgentReply(t(lang, "location_outside_uae") + "\n\n" + t(lang, "ask_location_again"))
        if result.status == "UNKNOWN" or not result.address_text:
            return AgentReply(t(lang, "ask_location_again"))

        flow["location"] = {
            "address_text": result.address_text[:1000],
            "lat": result.lat,
            "lng": result.lng,
            "maps_url": result.maps_url or maps_link(result.lat, result.lng),
            "area": result.area,
            "serviceability": result.status,
            "source": result.source,
        }
        flow["stage"] = STAGE_CONFIRM_LOCATION
        self._save(conversation, flow)

        prefix = ""
        if result.status == "SERVICEABLE" and result.area:
            prefix = t(lang, "location_serviceable", area=result.area) + "\n\n"
        elif result.status == "NEEDS_REVIEW":
            prefix = t(lang, "location_needs_review") + "\n\n"
        return AgentReply(
            prefix
            + t(lang, "confirm_location", address=result.address_text)
            + "\n\n"
            + t(lang, "confirm_yes_hint")
        )

    def _handle_location_confirmation(
        self,
        conversation: Conversation,
        flow: dict[str, Any],
        text: str,
        location: dict[str, Any] | None,
    ) -> AgentReply:
        lang = normalize_language(str(flow.get("language") or "en"))
        if is_no(text):
            flow["stage"] = STAGE_LOCATION
            flow["location"] = {}
            self._save(conversation, flow)
            return AgentReply(t(lang, "location_corrected"))
        if is_yes(text):
            flow["stage"] = STAGE_HEADCOUNT
            self._save(conversation, flow)
            return AgentReply(t(lang, "ask_headcount"))
        # A fresh pin or address at this point is a correction, so re-assess it.
        if location or parse_location_input(text).maps_url or len(text.split()) >= 3:
            flow["stage"] = STAGE_LOCATION
            self._save(conversation, flow)
            return self._handle_location(conversation, flow, text, location)
        existing = flow.get("location") or {}
        return AgentReply(
            t(lang, "confirm_location", address=existing.get("address_text", ""))
            + "\n\n"
            + t(lang, "confirm_yes_hint")
        )

    # --------------------------------------------------------------- headcount

    def _handle_headcount(
        self, conversation: Conversation, flow: dict[str, Any], text: str
    ) -> AgentReply:
        lang = normalize_language(str(flow.get("language") or "en"))
        value = parse_headcount(text)
        if value is None:
            return AgentReply(t(lang, "headcount_invalid"))
        flow["headcount"] = value
        flow["stage"] = STAGE_DATE
        self._save(conversation, flow)
        return AgentReply(t(lang, "ask_date"))

    # -------------------------------------------------------------------- date

    def _handle_date(
        self, conversation: Conversation, flow: dict[str, Any], text: str
    ) -> AgentReply:
        lang = normalize_language(str(flow.get("language") or "en"))
        result = parse_date_detail(text, _today(self.timezone))
        if not result.value:
            # Be honest about *why* a date was refused instead of a generic ask.
            if result.reason == "past":
                return AgentReply(t(lang, "date_past"))
            return AgentReply(t(lang, "date_invalid"))
        flow["date"] = result.value
        flow["stage"] = STAGE_TIME
        self._save(conversation, flow)
        return AgentReply(
            t(lang, "ask_time", slots=slot_message(lang)) + "\n\n" + t(lang, "confirm_yes_hint")
        )

    # -------------------------------------------------------------------- time

    def _handle_time(
        self, conversation: Conversation, flow: dict[str, Any], text: str
    ) -> AgentReply:
        lang = normalize_language(str(flow.get("language") or "en"))
        slot = parse_time_slot(text)
        if not slot:
            return AgentReply(t(lang, "time_invalid") + "\n\n" + t(lang, "ask_time", slots=slot_message(lang)))
        flow["time"] = slot
        requested = parse_clock_label(text)
        if requested:
            flow["requested_time"] = requested
        else:
            flow.pop("requested_time", None)
        flow["stage"] = STAGE_REVIEW
        self._save(conversation, flow)
        return AgentReply(self._review_text(flow) + "\n\n" + t(lang, "confirm_yes_hint"))

    # ------------------------------------------------------------------ review

    def _review_text(self, flow: dict[str, Any]) -> str:
        lang = normalize_language(str(flow.get("language") or "en"))
        location = flow.get("location") or {}
        time_label = _slot_label(lang, str(flow.get("time", "")))
        requested = str(flow.get("requested_time") or "").strip()
        if requested:
            time_label = f"{time_label} · {requested}"
        lines = [
            t(lang, "review_header"),
            f"• {t(lang, 'summary_name')}: {flow.get('name', '')}",
            f"• {t(lang, 'summary_location')}: {location.get('address_text', '')}",
            f"• {t(lang, 'summary_headcount')}: {flow.get('headcount', 0)}",
            f"• {t(lang, 'summary_date')}: {format_date_human(str(flow.get('date', '')), lang)}",
            f"• {t(lang, 'summary_time')}: {time_label}",
            "",
            t(lang, "review_footer"),
        ]
        return "\n".join(lines)

    def _handle_review(
        self,
        conversation: Conversation,
        flow: dict[str, Any],
        text: str,
        customer: Customer,
    ) -> AgentReply:
        lang = normalize_language(str(flow.get("language") or "en"))

        if wants_cancel(text):
            self._reset_draft(conversation, flow)
            return AgentReply(
                "No problem at all — I've stopped this request. Nothing has been booked. "
                "Whenever you'd like to try again, I'm right here. 🍦"
            )
        if is_no(text):
            flow["stage"] = STAGE_LOCATION if not flow.get("location") else STAGE_DATE
            self._save(conversation, flow)
            return AgentReply(t(lang, "change_what"))
        if is_yes(text):
            return self._submit(conversation, flow, customer)

        # A bare new value ("40 guests", "next Friday") is a natural correction.
        target = change_target(text)
        changes, location_change, location_error = self._extract_changes(
            text, None, target, True
        )
        if location_change:
            changes["location"] = location_change
        if location_error == "outside":
            return AgentReply(
                t(lang, "location_outside_uae") + "\n\n" + t(lang, "ask_location_again")
            )
        if location_error == "unknown":
            return AgentReply(t(lang, "ask_location_again"))
        if changes:
            return self._apply_draft_changes(conversation, flow, customer, changes)
        if target:
            return self._ask_for_change(conversation, flow, target)
        return AgentReply(t(lang, "not_understood", hint=t(lang, "change_what")))

    def _submit(
        self,
        conversation: Conversation,
        flow: dict[str, Any],
        customer: Customer,
    ) -> AgentReply:
        lang = normalize_language(str(flow.get("language") or "en"))
        missing = [
            key
            for key in ("name", "headcount", "date", "time")
            if not flow.get(key)
        ]
        if not (flow.get("location") or {}).get("address_text"):
            missing.append("location")
        if missing:
            next_stage = {
                "name": STAGE_NAME,
                "location": STAGE_LOCATION,
                "headcount": STAGE_HEADCOUNT,
                "date": STAGE_DATE,
                "time": STAGE_TIME,
            }[missing[0]]
            flow["stage"] = next_stage
            self._save(conversation, flow)
            prompt = {
                STAGE_NAME: t(lang, "ask_name"),
                STAGE_LOCATION: t(lang, "ask_location"),
                STAGE_HEADCOUNT: t(lang, "ask_headcount"),
                STAGE_DATE: t(lang, "ask_date"),
                STAGE_TIME: t(lang, "ask_time", slots=slot_message(lang)),
            }[next_stage]
            return AgentReply(prompt)

        location = flow.get("location") or {}
        business = self.business
        assert business is not None
        requested_time = str(flow.get("requested_time") or "").strip()
        customer_note = str(flow.get("note") or "").strip()
        if requested_time:
            customer_note = (
                f"{customer_note} | Requested time: {requested_time}".strip(" |")
            )
        draft = bookings.DraftBooking(
            customer_name=str(flow.get("name") or customer.verified_name or "Customer"),
            language=lang,
            phone_number=customer.phone_number or customer.whatsapp_id or "",
            address_text=str(location.get("address_text") or ""),
            location_lat=_as_float(location.get("lat")),
            location_lng=_as_float(location.get("lng")),
            maps_url=location.get("maps_url"),
            location_source=str(location.get("source") or "manual"),
            area=str(location.get("area") or ""),
            serviceability=str(location.get("serviceability") or "UNKNOWN"),
            headcount=int(flow.get("headcount") or 0),
            event_date=str(flow.get("date") or ""),
            time_slot=str(flow.get("time") or ""),
            customer_note=customer_note,
        )
        outcome = bookings.submit_booking(
            self.db,
            self.settings,
            business=business,
            customer=customer,
            conversation=conversation,
            draft=draft,
            notify_customer_immediately=False,
        )
        booking = outcome.booking
        flow["stage"] = STAGE_DONE
        flow["booking_id"] = booking.id
        self._save(conversation, flow)

        if outcome.offered_driver is not None:
            return AgentReply(
                t(lang, "submitted_pending", name=booking.customer_name)
            )
        return AgentReply(
            t(
                lang,
                "submitted_no_driver",
                name=booking.customer_name,
                date=format_date_human(booking.event_date, lang),
                time=_slot_label(lang, booking.time_slot),
            )
        )

    # -------------------------------------------------------------- after submit

    def _latest_or_active(self, conversation: Conversation):
        active = bookings.latest_active_booking(self.db, conversation.id)
        if active is not None:
            return active
        return bookings.latest_booking_for_conversation(self.db, conversation.id)

    def _handle_done(
        self,
        conversation: Conversation,
        flow: dict[str, Any],
        text: str,
        customer: Customer,
        location: dict[str, Any] | None = None,
    ) -> AgentReply:
        lang = normalize_language(str(flow.get("language") or "en"))
        booking = self._latest_or_active(conversation)

        if wants_new_booking(text):
            reset = self._reset_draft(conversation, flow)
            reset["stage"] = STAGE_LOCATION
            self._save(conversation, reset)
            return AgentReply(t(lang, "new_booking_location"))

        # "Can you send the request again?" is a real action, never an AI guess.
        if wants_resend(text):
            if booking is None:
                return AgentReply(t(lang, "booking_not_found"))
            return self._resend(booking, lang)

        if booking is not None and wants_cancel(text):
            if booking.status in bookings.CLOSED_STATUSES:
                return AgentReply(t(lang, "status_cancelled", ref=booking.reference))
            flow["stage"] = STAGE_CANCEL_CONFIRM
            flow["target_booking_id"] = booking.id
            self._save(conversation, flow)
            return AgentReply(
                t(
                    lang,
                    "cancel_confirm",
                    ref=booking.reference,
                    date=format_date_human(booking.event_date, lang),
                    time=_slot_label(lang, booking.time_slot),
                )
                + "\n\n"
                + t(lang, "cancel_hint")
            )

        if booking is not None and wants_reschedule(text):
            flow["stage"] = STAGE_RESCHEDULE_DATE
            flow["target_booking_id"] = booking.id
            self._save(conversation, flow)
            return AgentReply(t(lang, "ask_reschedule_date", ref=booking.reference))

        if booking is not None and booking.status == bookings.AWAITING_CUSTOMER:
            if is_yes(text):
                if bookings.confirm_availability(
                    self.db,
                    self.settings,
                    booking,
                    actor_type="customer",
                    actor_id=customer.id,
                    notify=False,
                ):
                    driver = bookings.booking_driver(self.db, booking)
                    return AgentReply(
                        t(
                            lang,
                            "availability_confirmed",
                            name=booking.customer_name,
                            driver=driver.name if driver else "our driver",
                            date=format_date_human(booking.event_date, lang),
                            time=_slot_label(lang, booking.time_slot),
                        )
                    )
            if is_no(text):
                flow["stage"] = STAGE_RESCHEDULE_DATE
                flow["target_booking_id"] = booking.id
                self._save(conversation, flow)
                return AgentReply(t(lang, "ask_reschedule_date", ref=booking.reference))

        if booking is not None and (
            asks_booking_status(text)
            or _contains(
                text,
                (
                    "my booking",
                    "booking status",
                    "any update",
                    "حجزي",
                    "حالة",
                    "بکنگ",
                    "बुकिंग",
                    "ബുക്കിംഗ്",
                    "புக்கிங்",
                    "বুকিং",
                    "booking ko",
                ),
            )
        ):
            return AgentReply(self._status_text(booking, lang))

        if (
            booking is not None
            and is_yes(text)
            and booking.status not in bookings.CLOSED_STATUSES
        ):
            # A repeated "yes" after submission is not a new instruction: answer
            # with the real current state instead of "I didn't understand".
            return AgentReply(self._status_text(booking, lang))

        # A thank-you/bye after submission is social glue, not a new address.
        if is_social_acknowledgement(text):
            return AgentReply(t(lang, "ask_anything_else"))

        if is_greeting(text) and flow.get("name"):
            return AgentReply(t(lang, "greeting_return", name=flow["name"]))

        # Small talk should never be mistaken for a booking change.
        if re.match(
            r"^(?:thanks|thank you|bye|goodbye|see you|talk soon|cheers|great|perfect|awesome)\b",
            text.strip().lower(),
        ):
            return AgentReply(t(lang, "ask_anything_else"))

        # A bare new value ("8pm", "40 people", a new address) updates the booking.
        if booking is not None and booking.status not in bookings.CLOSED_STATUSES:
            target = change_target(text)
            if not target:
                date_value = parse_date_detail(text, _today(self.timezone)).value
                slot = parse_time_slot(text)
                headcount = parse_headcount(text)
                if (
                    not date_value
                    and not slot
                    and headcount is None
                    and (
                        location
                        or parse_location_input(text).maps_url
                        or self._looks_like_place(text)
                    )
                ):
                    target = "location"
            changes, location_change, location_error = self._extract_changes(
                text, location, target, True
            )
            if location_change:
                changes["location"] = location_change
            if location_error == "outside":
                return AgentReply(
                    t(lang, "location_outside_uae") + "\n\n" + t(lang, "ask_location_again")
                )
            if location_error == "unknown":
                return AgentReply(t(lang, "ask_location_again"))
            if changes:
                return self._apply_booking_changes(conversation, flow, customer, changes)

        if is_greeting(text):
            return AgentReply(t(lang, "greeting"))

        return AgentReply(
            t(lang, "not_understood", hint=t(lang, "ask_anything_else"))
        )

    def _resend(self, booking, lang: str) -> AgentReply:
        outcome = bookings.resend_booking_request(
            self.db, self.settings, booking, provider=None
        )
        if outcome.result in {"offer_sent", "offer_resent"}:
            return AgentReply(t(lang, "resend_sent"))
        if outcome.result == "no_driver":
            return AgentReply(t(lang, "resend_no_driver"))
        # Confirmed or closed: state the real current position rather than
        # claiming a new request was sent.
        return AgentReply(self._status_text(outcome.booking, lang))

    def _status_text(self, booking, lang: str) -> str:
        from backend.app.bookings.service import booking_driver

        driver = booking_driver(self.db, booking)
        if booking.status == bookings.CONFIRMED:
            return t(
                lang,
                "status_confirmed",
                ref=booking.reference,
                driver=driver.name if driver else "our driver",
                date=format_date_human(booking.event_date, lang),
                time=_slot_label(lang, booking.time_slot),
            )
        if booking.status in bookings.CLOSED_STATUSES:
            return t(lang, "status_cancelled", ref=booking.reference)
        if booking.status == bookings.AWAITING_CUSTOMER:
            return t(
                lang,
                "status_awaiting",
                date=format_date_human(booking.event_date, lang),
                time=_slot_label(lang, booking.time_slot),
                ref=booking.reference,
            )
        return t(
            lang,
            "status_pending",
            ref=booking.reference,
            date=format_date_human(booking.event_date, lang),
            time=_slot_label(lang, booking.time_slot),
        )

    # ------------------------------------------------------------------ cancel

    def _handle_cancel_confirm(
        self, conversation: Conversation, flow: dict[str, Any], text: str
    ) -> AgentReply:
        lang = normalize_language(str(flow.get("language") or "en"))
        booking = self._target_booking(conversation, flow)
        if booking is None:
            self._reset_stage(conversation, flow, STAGE_DONE)
            return AgentReply(t(lang, "booking_not_found"))
        if is_yes(text):
            bookings.cancel_booking(
                self.db,
                self.settings,
                booking,
                actor_type="customer",
                actor_id=conversation.customer_id,
                reason="customer request in chat",
                notify=False,
            )
            self._reset_stage(conversation, flow, STAGE_DONE)
            return AgentReply(
                t(lang, "cancelled", name=booking.customer_name, ref=booking.reference)
            )
        self._reset_stage(conversation, flow, STAGE_DONE)
        return AgentReply(t(lang, "ask_anything_else"))

    # -------------------------------------------------------------- reschedule

    def _handle_reschedule_date(
        self, conversation: Conversation, flow: dict[str, Any], text: str
    ) -> AgentReply:
        lang = normalize_language(str(flow.get("language") or "en"))
        booking = self._target_booking(conversation, flow)
        if booking is None:
            self._reset_stage(conversation, flow, STAGE_DONE)
            return AgentReply(t(lang, "booking_not_found"))
        if wants_cancel(text):
            self._reset_stage(conversation, flow, STAGE_DONE)
            return AgentReply(t(lang, "ask_anything_else"))
        result = parse_date_detail(text, _today(self.timezone))
        if not result.value:
            return AgentReply(t(lang, "ask_reschedule_date", ref=booking.reference))
        flow["pending_date"] = result.value
        flow["stage"] = STAGE_RESCHEDULE_TIME
        self._save(conversation, flow)
        return AgentReply(
            t(lang, "ask_reschedule_time", date=format_date_human(result.value, lang))
            + "\n\n"
            + t(lang, "confirm_yes_hint")
        )

    def _handle_reschedule_time(
        self, conversation: Conversation, flow: dict[str, Any], text: str
    ) -> AgentReply:
        lang = normalize_language(str(flow.get("language") or "en"))
        booking = self._target_booking(conversation, flow)
        if booking is None:
            self._reset_stage(conversation, flow, STAGE_DONE)
            return AgentReply(t(lang, "booking_not_found"))
        slot = parse_time_slot(text)
        if not slot:
            date_value = str(flow.get("pending_date") or booking.event_date)
            return AgentReply(
                t(lang, "time_invalid")
                + "\n\n"
                + t(lang, "ask_reschedule_time", date=format_date_human(date_value, lang))
            )
        new_date = str(flow.get("pending_date") or booking.event_date)
        bookings.reschedule_booking(
            self.db,
            self.settings,
            booking,
            event_date=new_date,
            time_slot=slot,
            actor_type="customer",
            actor_id=conversation.customer_id,
            notify_customer_after=False,
        )
        self._reset_stage(conversation, flow, STAGE_DONE)
        return AgentReply(
            t(
                lang,
                "reschedule_done",
                name=booking.customer_name,
                ref=booking.reference,
                date=format_date_human(new_date, lang),
                time=_slot_label(lang, slot),
            )
        )

    def _target_booking(self, conversation: Conversation, flow: dict[str, Any]):
        booking_id = str(flow.get("target_booking_id") or flow.get("booking_id") or "")
        if booking_id:
            try:
                return bookings.get_booking(self.db, booking_id)
            except Exception:
                pass
        return self._latest_or_active(conversation)

    # ------------------------------------------------------------------ helpers

    def _reset_draft(self, conversation: Conversation, flow: dict[str, Any]) -> dict[str, Any]:
        kept = {
            "stage": STAGE_DONE,
            "language": flow.get("language", "en"),
            "name": flow.get("name", ""),
            "location": {},
            "headcount": 0,
            "date": "",
            "time": "",
        }
        self._save(conversation, kept)
        return kept

    def _reset_stage(
        self, conversation: Conversation, flow: dict[str, Any], stage: str
    ) -> None:
        flow["stage"] = stage
        flow.pop("target_booking_id", None)
        flow.pop("pending_date", None)
        flow.pop("pending_time", None)
        flow.pop("change_pending", None)
        self._save(conversation, flow)

    def _should_answer_question(self, stage: str, text: str) -> bool:
        if not text or len(text.split()) < 2:
            return False
        if stage == STAGE_LANGUAGE:
            return False
        if stage == STAGE_NAME and parse_name(text):
            return False
        if asks_booking_status(text):
            return False
        if wants_resend(text):
            return False
        if is_yes(text) or is_no(text) or wants_cancel(text) or wants_reschedule(text):
            return False
        if parse_location_input(text).maps_url:
            return False
        if stage in (STAGE_LOCATION, STAGE_CONFIRM_LOCATION, STAGE_DONE) and self._looks_like_place(text):
            return False
        if parse_headcount(text) is not None and len(text.split()) <= 3:
            return False
        if parse_date_detail(text, _today(self.timezone)).value:
            return False
        if parse_time_slot(text):
            return False
        return _has_question_shape(text) or _contains(text, _PRICE_WORDS + _AREA_WORDS)

    def _answer_question(
        self, conversation: Conversation, flow: dict[str, Any], text: str
    ) -> AgentReply:
        lang = normalize_language(str(flow.get("language") or "en"))
        answer = self._knowledge_answer(text)
        if not answer:
            answer = self._ai_answer(conversation, flow, text, lang)
        if answer:
            prompt = self._current_prompt(conversation, flow, lang)
            return AgentReply(answer + ("\n\n" + prompt if prompt else ""))
        business = self.business
        assert business is not None
        record_gap(self.db, business.id, text)
        prompt = self._current_prompt(conversation, flow, lang)
        return AgentReply(
            t(lang, "fallback_unknown") + ("\n\n" + prompt if prompt else "")
        )

    def _knowledge_answer(self, text: str) -> str | None:
        lowered = text.lower()
        if _contains(lowered, _PRICE_WORDS):
            return (
                "Every celebration is a little different, so our team gives you a clear quote before "
                "anything is confirmed — no surprises. If you tell me the date, time and guest count, "
                "I'll get your request to them. 🍦"
            )
        if _contains(lowered, _AREA_WORDS):
            zones = [
                str(zone.get("name"))
                for zone in (self.setting.delivery_zones or [])
                if zone.get("enabled", True)
            ]
            if zones:
                return (
                    "We bring the van across Abu Dhabi and the surrounding areas, including: "
                    + ", ".join(zones)
                    + ". Share your location pin or address and I'll check it honestly for you."
                )
        business = self.business
        assert business is not None
        answer = company_answer(business, self.setting, text)
        if answer:
            return answer
        return search_faq(self.db, business.id, text)

    def _ai_answer(
        self,
        conversation: Conversation,
        flow: dict[str, Any],
        text: str,
        lang: str,
    ) -> str | None:
        """Optional, grounded fallback. Never used to invent availability or policy."""
        if (
            not self.settings.ai_enabled
            or self.settings.ai_provider != "openai_compatible"
            or self.provider.name == "offline-rules"
        ):
            return None
        zones = ", ".join(
            str(zone.get("name"))
            for zone in (self.setting.delivery_zones or [])
            if zone.get("enabled", True)
        )
        language_name = LANGUAGE_NAMES.get(lang, "English")
        system_prompt = (
            "You are the warm WhatsApp assistant for Oasis Ice Cream Cafe LLC in the UAE. "
            f"Reply in {language_name}. Answer ONLY from the supplied business facts and the current "
            "booking state. Never invent prices, availability, booking status or policies. If the "
            "facts do not contain the answer, return an empty answer. Keep it under 3 short sentences."
        )
        business = self.business
        assert business is not None
        facts = (
            f"Business: {business.name}\n"
            f"Description: {business.description}\n"
            f"Address: {business.address}\n"
            f"Contact: {business.contact_phone} / {business.contact_email}\n"
            f"Service areas: {zones}\n"
            f"Cancellation policy: {self.setting.cancellation_policy}\n"
            f"Support: {self.setting.support_instructions}\n"
        )
        location = flow.get("location") or {}
        booking_state = (
            f"name={flow.get('name') or ''}; location={location.get('address_text', '')}; "
            f"guests={flow.get('headcount') or ''}; date={flow.get('date') or ''}; "
            f"time={flow.get('time') or ''}"
        )
        recent = self._recent_customer_messages(conversation)
        tool = {
            "name": "answer_question",
            "description": "Return a grounded answer, or an empty answer when unsure.",
            "parameters": {
                "type": "object",
                "properties": {"answer": {"type": "string"}},
                "required": ["answer"],
            },
        }
        try:
            decision = self.provider.generate_decision(
                system_prompt=system_prompt,
                user_prompt=(
                    f"Business facts:\n{facts}\n\n"
                    f"Current booking state:\n{booking_state}\n\n"
                    f"Recent customer messages (oldest first):\n{recent}\n\n"
                    f"Customer question: {text}"
                ),
                tools=[tool],
                model=self.settings.ai_model,
                timeout_seconds=self.settings.ai_request_timeout_seconds,
                max_output_tokens=250,
            )
        except Exception:
            logger.warning("booking_ai_fallback_failed")
            return None
        answer = str(decision.arguments.get("answer", "")).strip()
        if not answer or answer.lower() in {"unknown", "i don't know", "no answer"}:
            return None
        return answer

    def _recent_customer_messages(self, conversation: Conversation, limit: int = 5) -> str:
        """A short, bounded slice of this conversation for grounded follow-up answers.

        Only this customer's own messages are used, and only a few of them, so the
        model gets context without an unbounded prompt or another customer's data.
        """
        rows = list(
            self.db.scalars(
                select(Message)
                .where(
                    Message.conversation_id == conversation.id,
                    Message.direction == "INBOUND",
                )
                .order_by(Message.created_at.desc())
                .limit(limit)
            ).all()
        )
        lines = [str(row.text_preview) for row in reversed(rows) if row.text_preview]
        return "\n".join(f"- {line}" for line in lines) or "(none)"

    def _current_prompt(
        self, conversation: Conversation, flow: dict[str, Any], lang: str
    ) -> str:
        stage = str(flow.get("stage") or STAGE_DONE)
        prompts = {
            STAGE_NAME: t(lang, "ask_name"),
            STAGE_LOCATION: t(lang, "ask_location"),
            STAGE_CONFIRM_LOCATION: t(
                lang,
                "confirm_location",
                address=(flow.get("location") or {}).get("address_text", ""),
            ),
            STAGE_HEADCOUNT: t(lang, "ask_headcount"),
            STAGE_DATE: t(lang, "ask_date"),
            STAGE_TIME: t(lang, "ask_time", slots=slot_message(lang)),
            STAGE_REVIEW: self._review_text(flow),
            STAGE_CANCEL_CONFIRM: t(lang, "cancel_hint"),
            STAGE_RESCHEDULE_DATE: t(lang, "ask_date"),
            STAGE_RESCHEDULE_TIME: t(lang, "ask_time", slots=slot_message(lang)),
        }
        return prompts.get(stage, "")


def _as_float(value: Any) -> float | None:
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _slot_label(lang: str, slot: str) -> str:
    from backend.app.bookings.service import slot_label

    return slot_label(lang, slot)


def _has_question_shape(text: str) -> bool:
    lowered = text.lower()
    if "?" in lowered or "؟" in lowered:
        return True
    starters = (
        "what",
        "where",
        "when",
        "why",
        "how",
        "who",
        "which",
        "do you",
        "can you",
        "is there",
        "are you",
        "tell me",
        "price",
        "cost",
        "menu",
        "open",
        "contact",
        "deliver",
        "coverage",
        # Arabic / Urdu / Hindi / Malayalam / Tamil / Bengali / Tagalog
        "ما",
        "هل",
        "كم",
        "أين",
        "متى",
        "كيف",
        "کیا",
        "کہاں",
        "کب",
        "क्या",
        "कहाँ",
        "कब",
        "कैसे",
        "कितना",
        "എന്ത",
        "എവിടെ",
        "എപ്പോൾ",
        "என்ன",
        "எங்கே",
        "எப்போது",
        "কী",
        "কোথায়",
        "কখন",
        "ano",
        "saan",
        "kailan",
        "magkano",
    )
    return any(lowered.startswith(starter) for starter in starters)
