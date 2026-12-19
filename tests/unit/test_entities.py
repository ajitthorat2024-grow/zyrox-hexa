"""Order-id extraction (plan order-id-extraction): ids such as ZR-2026-001001 are read whole.

Invented text only. Spec: plan.md "Found 15 Dec" and `.claude/reports/order-id-extraction-plan.md`.
"""

import time

import pytest

from zyrox.classify.entities import ORDER_FORMAT, Entity, extract, order_id_if_real


def orders(text: str) -> list[str]:
    return [e.value for e in extract(text) if e.type == "order_id"]


# ---- the bug: a three-part id was cut to its first two parts ------------------------------


def test_a_three_part_order_id_is_read_whole() -> None:
    assert orders("Order ZR-2026-001001 arrived late") == ["ZR-2026-001001"]


def test_a_three_part_order_id_is_never_cut_to_two_parts() -> None:
    assert "ZR-2026" not in orders("Order ZR-2026-001001 arrived late")


@pytest.mark.parametrize(
    "text", ["order no: ZR-2026-000123", "Order #ZR-2026-000123", "order id ZR-2026-000123"]
)
def test_the_wording_around_the_id_does_not_matter(text: str) -> None:
    assert orders(text) == ["ZR-2026-000123"]


def test_an_id_at_the_end_of_a_sentence_is_read_whole() -> None:
    assert orders("Where is order ZR-2026-004455.") == ["ZR-2026-004455"]


# ---- plain ids keep working ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("order 4410", "4410"),
        ("order number 123456789012", "123456789012"),
        ("my #88231 is missing", "88231"),
        ("Order AB-12345 is late", "AB-12345"),
    ],
)
def test_plain_ids_are_read_as_written(text: str, expected: str) -> None:
    assert orders(text) == [expected]


def test_lowercase_ids_are_upper_cased() -> None:
    assert orders("order zr-2026-001001") == ["ZR-2026-001001"]


def test_an_id_with_no_letter_prefix_is_read() -> None:
    assert orders("ORD 55120") == ["55120"]


# ---- what is not an order id -------------------------------------------------------------------


def test_too_few_digits_is_not_an_order_id() -> None:
    assert orders("order 123") == []


def test_thirteen_digits_is_not_read_as_a_whole_id() -> None:
    assert "1234567890123" not in orders("order 1234567890123")


@pytest.mark.parametrize("text", ["call me on 98765 43210", "call +91 98765 43210 today"])
def test_phone_numbers_without_an_order_word_are_not_order_ids(text: str) -> None:
    assert orders(text) == []


def test_text_without_an_id_gives_nothing() -> None:
    assert extract("Hello, where is my parcel?") == []


# ---- amounts and limits stay as they were ------------------------------------------------------


def test_an_amount_is_still_read_without_commas() -> None:
    assert Entity("amount", "1299.50") in extract("Please refund Rs. 1,299.50 to me")


def test_an_id_and_an_amount_are_both_found() -> None:
    found = extract("Order ZR-2026-001001, refund Rs. 500")
    assert Entity("order_id", "ZR-2026-001001") in found
    assert Entity("amount", "500") in found


def test_at_most_ten_entities_are_returned() -> None:
    text = " ".join(f"order {10000 + n}" for n in range(15))
    assert len(extract(text)) == 10


def test_the_same_id_written_twice_is_listed_once() -> None:
    assert orders("order ZR-2026-001001 and again order ZR-2026-001001") == ["ZR-2026-001001"]


# ---- the model's id is kept only when it has the right shape and is written in the mail ---------


def test_the_format_accepts_a_three_part_id() -> None:
    assert ORDER_FORMAT.match("ZR-2026-001001")


@pytest.mark.parametrize("value", ["ZR-2026", "4410", "AB-12345", "zr-2026-001001"])
def test_the_format_accepts_the_known_shapes(value: str) -> None:
    assert ORDER_FORMAT.match(value)


@pytest.mark.parametrize("value", ["", "hello world", "ZR-2026-001001-9", "12", "1234567890123"])
def test_the_format_rejects_other_shapes(value: str) -> None:
    assert not ORDER_FORMAT.match(value)


def test_a_full_id_written_in_the_mail_is_kept() -> None:
    kept = order_id_if_real("ZR-2026-001001", "Hi, order ZR-2026-001001 is late")
    assert kept == Entity("order_id", "ZR-2026-001001")


def test_the_model_id_is_matched_without_regard_to_case_and_returned_upper_case() -> None:
    kept = order_id_if_real("zr-2026-001001", "order ZR-2026-001001 please")
    assert kept == Entity("order_id", "ZR-2026-001001")


def test_an_id_the_model_invented_is_dropped() -> None:
    assert order_id_if_real("ZR-2026-777777", "Hi, order ZR-2026-001001 is late") is None


def test_a_good_shape_that_is_not_in_the_mail_is_dropped() -> None:
    assert order_id_if_real("ZR-2026", "Hi, my parcel is late") is None


@pytest.mark.parametrize("value", [None, ""])
def test_no_model_id_gives_nothing(value: str | None) -> None:
    assert order_id_if_real(value, "order ZR-2026-001001") is None


# ---- hostile input stays fast -------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    ["A-1111-" * 7_143, "order " + "1" * 10_000, "order " + "A-1111-" * 5_000, "#" * 50_000],
)
def test_pathological_input_is_read_in_under_a_second(text: str) -> None:
    started = time.perf_counter()
    extract(text)
    order_id_if_real("A-1111-1111", text)
    assert time.perf_counter() - started < 1.0


# ---- PR-B: "Invoice", "Inv" and "Ref" lead-ins (prefix and dash required) -----------------------


@pytest.mark.parametrize(
    "text",
    [
        "Invoice ZR-2026-000154",
        "Inv no. ZR-2026-000154",
        "INV ZR-2026-000154",
        "ref ZR-2026-000154",
        "Ref: ZR-2026-000154",
        "reference ZR-2026-000154",
        "Reference: ZR-2026-000154",
        "Invoice #ZR-2026-000154 is attached",
        "Please see invoice number ZR-2026-000154.",
    ],
)
def test_invoice_and_reference_ids_are_read_whole(text: str) -> None:
    assert orders(text) == ["ZR-2026-000154"]


@pytest.mark.parametrize(
    "text",
    [
        "ref 2024",
        "ref 12345",
        "invoice 5 pages attached",
        "invoice total",
        "inv 2024",
        "inv 12345",
        "reference 2024",
        "invoice 98765 43210",
        "Invoice call +91 98765 43210",
        "ref +91 98765 43210",
        "refund-12345",
        "prefer-12345",
        "ref 1234",
        "border-12345",
        "record-1234",
    ],
)
def test_invoice_or_ref_without_a_prefixed_id_is_not_an_order_id(text: str) -> None:
    assert orders(text) == []


def test_the_order_lead_in_still_reads_a_plain_number() -> None:
    assert orders("order 4410") == ["4410"]


def test_a_long_input_full_of_invoice_and_ref_words_is_fast() -> None:
    started = time.perf_counter()
    for text in (
        "invoice " * 5_000,
        "ref " * 10_000,
        "inv ref reference invoice " + "A-" * 10_000,
        "Invoice " + "A-1111-" * 5_000,
        "reference #" + "1" * 10_000,
    ):
        extract(text)
    assert time.perf_counter() - started < 1.0
