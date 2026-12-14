"""G6b grounding: multi-segment demo record ids (ZR-2026-001005, RF-000123). Pure, no database.

All names and ids below are invented.
"""

from __future__ import annotations

import time
from decimal import Decimal

import pytest

from zyrox.guardrails.grounding import (
    Allowed,
    GroundingResult,
    grounding_check,
)

ORDER = "ZR-2026-001005"
REFUND = "RF-000123"


def ids_only(*ids: str) -> Allowed:
    return Allowed(amounts=set(), dates=set(), ids=set(ids), names=set(), currency="INR")


@pytest.mark.parametrize(
    "text",
    [
        "Order ZR-2026-001005",
        "Order zr-2026-001005",
        "Order #ZR-2026-001005",
        "Order #zr-2026-001005 is here",
        "Your order ZR-2026-001005 is shipped.",
        "Your order ZR-2026-001005.",
        "Your order (ZR-2026-001005), thanks",
        "Your order ZR-2026-001005, thanks",
    ],
)
def test_the_full_record_id_passes_in_any_case_with_or_without_hash(text: str) -> None:
    r = grounding_check(text, ids_only(ORDER))
    assert r.passed, r.unknown


def test_a_two_segment_refund_id_passes() -> None:
    assert grounding_check("Refund RF-000123 is approved.", ids_only(REFUND)).passed
    assert grounding_check("Refund #rf-000123.", ids_only(REFUND)).passed


def test_a_different_id_with_the_same_prefix_fails() -> None:
    r = grounding_check("Your order ZR-2026-001006 is shipped.", ids_only(ORDER))
    assert not r.passed
    assert [f.kind for f in r.unknown] == ["id"]


def test_a_different_refund_id_fails() -> None:
    assert not grounding_check("Refund RF-000124.", ids_only(REFUND)).passed


def test_the_id_prefix_alone_fails_when_only_the_full_id_is_allowed() -> None:
    assert not grounding_check("Your order ZR-2026 is shipped.", ids_only(ORDER)).passed


def test_the_bare_sequence_number_alone_fails() -> None:
    assert not grounding_check("Your order 001005 is shipped.", ids_only(ORDER)).passed


def test_a_truncated_or_extended_id_fails() -> None:
    assert not grounding_check("Order ZR-2026-0010050.", ids_only(ORDER)).passed
    assert not grounding_check("Order ZR-2026-001005-X.", ids_only(ORDER)).passed


def test_two_ids_in_one_reply_must_both_be_allowed() -> None:
    both = ids_only(ORDER, REFUND)
    assert grounding_check(f"Order {ORDER} and refund {REFUND}.", both).passed
    assert not grounding_check(f"Order {ORDER} and refund {REFUND}.", ids_only(ORDER)).passed
    assert not grounding_check(f"Order {ORDER} and refund {REFUND}.", ids_only(REFUND)).passed
    assert not grounding_check(f"Order {ORDER} and refund RF-999999.", both).passed


def _split_ids() -> list[str]:
    hyphens = [chr(0x2010), chr(0x2011), chr(0x2013)]  # unicode hyphen, non-breaking, en dash
    out = [f"Order ZR{h}2026{h}001005 shipped." for h in hyphens]
    zwsp, zwj = chr(0x200B), chr(0x200D)
    out += [
        f"Order ZR-2026{zwsp}-001005 shipped.",
        f"Order ZR-2026-{zwsp}001005 shipped.",
        f"Order ZR{zwj}-2026-001005 shipped.",
    ]
    return out


@pytest.mark.parametrize("text", _split_ids())
def test_an_id_split_by_a_zero_width_or_unicode_hyphen_character_fails_closed(
    text: str,
) -> None:
    assert not grounding_check(text, ids_only(ORDER)).passed


def test_existing_style_ids_still_work() -> None:
    a = ids_only("R-1001", "4521")
    assert grounding_check("Refund R-1001 for order #4521.", a).passed
    assert not grounding_check("Refund R-10010.", a).passed
    assert not grounding_check("Refund R-100.", a).passed


# ---------- end to end with the real templates ----------

DELIVERY = (
    "Hello Asha Rao,\n\nThank you for your message. "
    "The status of your order ZR-2026-001005 is shipped.\n\nKind regards,\nSupport team"
)
REFUND_TEXT = (
    "Hello Asha Rao,\n\nThank you for your message. "
    "Your refund RF-000123 for ₹2,450.00 is approved.\n\nKind regards,\nSupport team"
)


def test_the_filled_delivery_template_passes() -> None:
    a = Allowed(amounts=set(), dates=set(), ids={ORDER}, names={"Asha Rao"}, currency="INR")
    r = grounding_check(DELIVERY, a)
    assert r.passed, r.unknown


def test_the_filled_refund_template_passes() -> None:
    a = Allowed(
        amounts={Decimal("2450.00")},
        dates=set(),
        ids={REFUND},
        names={"Asha Rao"},
        currency="INR",
    )
    r = grounding_check(REFUND_TEXT, a)
    assert r.passed, r.unknown


def test_the_delivery_template_with_a_wrong_order_id_fails() -> None:
    a = Allowed(
        amounts=set(), dates=set(), ids={"ZR-2026-001006"}, names={"Asha Rao"}, currency="INR"
    )
    assert not grounding_check(DELIVERY, a).passed


# ---------- ReDoS guard ----------


def _fast(text: str) -> GroundingResult:
    best = float("inf")
    for _ in range(3):  # best of 3 CPU-time runs
        t0 = time.process_time()
        r = grounding_check(text, ids_only(ORDER))
        best = min(best, time.process_time() - t0)
    assert best < 3.0
    return r


@pytest.mark.parametrize(
    "text",
    [
        "AB-12-" * 3_333,
        "A-" * 9_999,
        "AB-12-" * 3_332 + "ZR-2026-001005",
        "A-1-" * 4_999,
        "-" * 19_999,
    ],
)
def test_hyphenated_hostile_text_finishes_fast(text: str) -> None:
    assert len(text) <= 19_999 + 14
    _fast(text)
