"""Property-based tests for the pure conversation parsers.

These complement the example-based suite: instead of one transcript, Hypothesis
feeds thousands of arbitrary strings through the parsers that decide whether a
message is social chatter, a resend request, a time slot or an exact clock. The
goal is to prove they never crash and never return an out-of-range value, so an
unexpected customer message can only fall back to the deterministic flow.

Hypothesis is a dev-only dependency (see pyproject.toml ``[dev]``).
"""

from __future__ import annotations

import re

from hypothesis import given, settings
from hypothesis import strategies as st

from backend.app.bookings.i18n import TIME_SLOTS
from backend.app.bookings.parsing import (
    is_social_acknowledgement,
    parse_clock_label,
    parse_time_slot,
    wants_resend,
)

SETTINGS = settings(max_examples=300, deadline=None)


@SETTINGS
@given(st.text(max_size=120))
def test_social_acknowledgement_never_raises(text: str) -> None:
    result = is_social_acknowledgement(text)
    assert isinstance(result, bool)


@SETTINGS
@given(st.text(max_size=120), st.characters(whitelist_categories=("Nd",)))
def test_social_acknowledgement_rejects_digits(text: str, digit: str) -> None:
    # A message containing a number carries booking data (guests, time, date),
    # so it must never be dismissed as pure social chatter.
    assert is_social_acknowledgement(f"{text} {digit}") is False


@SETTINGS
@given(st.text(max_size=120))
def test_resend_intent_never_raises(text: str) -> None:
    assert isinstance(wants_resend(text), bool)


@SETTINGS
@given(st.text(max_size=120))
def test_resend_intent_is_case_insensitive(text: str) -> None:
    phrase = "send it again"
    assert wants_resend(f"{text} {phrase}") is True
    assert wants_resend(f"{text} {phrase.upper()}") is True


@SETTINGS
@given(st.text(max_size=120))
def test_time_slot_never_raises_and_stays_in_range(text: str) -> None:
    slot = parse_time_slot(text)
    assert slot is None or slot in TIME_SLOTS


@SETTINGS
@given(st.text(max_size=120))
def test_clock_label_never_raises_and_is_well_formed(text: str) -> None:
    label = parse_clock_label(text)
    assert label is None or re.fullmatch(
        r"(?:[1-9]|1[0-2]):[0-5]\d (?:am|pm)|(?:[01]\d|2[0-3]):[0-5]\d", label
    )


@SETTINGS
@given(hour=st.integers(min_value=1, max_value=12), minute=st.integers(min_value=0, max_value=59))
def test_clock_label_round_trips_valid_times(hour: int, minute: int) -> None:
    text = f"please come at {hour}:{minute:02d} pm"
    assert parse_clock_label(text) == f"{hour}:{minute:02d} pm"


@SETTINGS
@given(hour=st.integers(min_value=0, max_value=23), minute=st.integers(min_value=0, max_value=59))
def test_24h_clock_label_round_trips(hour: int, minute: int) -> None:
    text = f"book it for {hour:02d}:{minute:02d}"
    assert parse_clock_label(text) == f"{hour:02d}:{minute:02d}"


@SETTINGS
@given(st.text(max_size=120))
def test_parse_time_slot_is_stable(text: str) -> None:
    # Parsing the same message twice must never drift; the agent replays stored
    # workflow text on every turn, so instability would rewrite bookings.
    assert parse_time_slot(text) == parse_time_slot(text)
