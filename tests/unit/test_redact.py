"""The redaction engine for structured personal data (RED-AUDIT PR a, ADR-0024 draft).

Written from the plan and Ajit's decisions of 2026-12-14, not from the code:
- email, UPI, phone, card, Aadhaar, PAN, IFSC and account number are found and masked;
- Aadhaar, PAN, UPI and IFSC become whole tokens ([AADHAAR] [PAN] [UPI] [IFSC]), nothing kept;
- email, phone, account and card keep today's formats (phone/account: stars + last 2, card: last 4);
- names and addresses are PR b, so nothing here asserts that they are hidden.

Interface the coder must match: ``zyrox.guardrails.redact.redact(text, *, known_names=()) ->
Redaction`` with ``.text``, ``.counts`` (class name -> int) and ``.total``; ``mask_pii`` stays.
"""

import dataclasses
import json
import re
import time
from collections import Counter
from pathlib import Path
from typing import Any

import pytest

from zyrox.guardrails.redact import Redaction, redact

SAMPLES = json.loads(
    (Path(__file__).parents[1] / "fixtures" / "pii_samples.json").read_text(encoding="utf-8")
)
POSITIVES: list[dict[str, Any]] = SAMPLES["positives"]
NEGATIVES: list[dict[str, Any]] = SAMPLES["negatives"]
STRUCTURED = ("email", "phone", "card", "aadhaar", "pan", "upi", "ifsc", "account")
RECALL_FLOOR = 0.95
BIG_RUN = re.compile(r"\d{6,}")


def ids(samples: list[dict[str, Any]]) -> list[str]:
    return [s["id"] for s in samples]


def expected_counts(sample: dict[str, Any]) -> dict[str, int]:
    return dict(Counter(item["class"] for item in sample["pii"]))


def nonzero(redaction: Redaction) -> dict[str, int]:
    return {k: v for k, v in redaction.counts.items() if v}


# 1. the original sensitive string never survives


@pytest.mark.parametrize("sample", POSITIVES, ids=ids(POSITIVES))
def test_masked_output_never_contains_the_original_sensitive_string(sample: dict[str, Any]) -> None:
    out = redact(sample["text"]).text
    for item in sample["pii"]:
        assert item["value"] not in out
        digits = re.sub(r"\D", "", item["value"])
        if len(digits) >= 9:
            assert digits not in re.sub(r"\D", "", out)
    assert not BIG_RUN.search(out), out


# 2. recall per class


@pytest.mark.parametrize("cls", STRUCTURED)
def test_recall_per_class_is_at_least_95_percent(cls: str) -> None:
    items = [(s, i) for s in POSITIVES for i in s["pii"] if i["class"] == cls]
    assert items, f"fixture has no {cls} samples"
    hidden = sum(1 for s, i in items if i["expected"] in redact(s["text"]).text)
    assert hidden / len(items) >= RECALL_FLOOR, f"{cls}: {hidden}/{len(items)}"


@pytest.mark.parametrize("sample", POSITIVES, ids=ids(POSITIVES))
def test_every_value_becomes_its_expected_mask_or_token(sample: dict[str, Any]) -> None:
    out = redact(sample["text"]).text
    for item in sample["pii"]:
        assert item["expected"] in out, (item["class"], out)


@pytest.mark.parametrize(
    ("cls", "token"),
    [("aadhaar", "[AADHAAR]"), ("pan", "[PAN]"), ("upi", "[UPI]"), ("ifsc", "[IFSC]")],
)
def test_aadhaar_pan_upi_and_ifsc_become_whole_tokens(cls: str, token: str) -> None:
    for sample in POSITIVES:
        for item in sample["pii"]:
            if item["class"] == cls:
                assert token in redact(sample["text"]).text
                assert item["expected"] == token


def test_aadhaar_keeps_no_digits() -> None:
    out = redact("My Aadhaar is 2345 6789 0123").text
    assert out == "My Aadhaar is [AADHAAR]"
    assert not re.search(r"\d", out)


def test_pan_keeps_no_letters_or_digits() -> None:
    assert redact("PAN: ABCDE1234F").text == "PAN: [PAN]"


def test_upi_is_a_token_and_a_dotted_handle_is_an_email() -> None:
    assert redact("pay invented.name@okaxis now").text == "pay [UPI] now"
    mail = redact("write a@b.example.test now")
    assert mail.text == "write a***@b***.example.test now"
    assert nonzero(mail) == {"email": 1}


def test_card_keeps_the_last_four() -> None:
    out = redact("card 4111 1111 1111 1111 ok").text
    assert out == "card ************1111 ok"


def test_phone_keeps_the_last_two() -> None:
    assert redact("call 9876543210 now").text == "call ********10 now"
    assert redact("call +91 98765 43210 now").text == "call **********10 now"


def test_account_number_with_a_cue_keeps_the_last_two() -> None:
    out = redact("A/c no 12345678901 please").text
    assert out == "A/c no *********01 please"


def test_devanagari_digit_phone_and_aadhaar_are_masked() -> None:
    assert redact("नंबर ९८७६५ ४३२१० है").text == "नंबर ********१० है"
    assert redact("आधार २३४५ ६७८९ ०१२३ है").text == "आधार [AADHAAR] है"


# 3. precision


@pytest.mark.parametrize("sample", NEGATIVES, ids=ids(NEGATIVES))
def test_nothing_that_is_not_personal_data_is_changed(sample: dict[str, Any]) -> None:
    result = redact(sample["text"])
    assert result.text == sample["text"]
    assert result.total == 0
    assert nonzero(result) == {}


def test_order_numbers_amounts_and_dates_survive() -> None:
    text = "Order 4410, AWB 12345678, Rs 42,990, INR 5,000.00, ₹1,29,900, due 14/12/2026"
    assert redact(text).text == text


def test_a_six_digit_number_without_a_cue_is_not_a_pin_code() -> None:
    assert redact("Order number 482913 is late").text == "Order number 482913 is late"


# 4. keep strings survive


@pytest.mark.parametrize("sample", POSITIVES, ids=ids(POSITIVES))
def test_the_harmless_parts_of_a_positive_sample_survive(sample: dict[str, Any]) -> None:
    out = redact(sample["text"]).text
    for keep in sample["keep"]:
        assert keep in out


# 5. counts


@pytest.mark.parametrize("sample", POSITIVES, ids=ids(POSITIVES))
def test_counts_per_class_are_exact_and_total_is_their_sum(sample: dict[str, Any]) -> None:
    result = redact(sample["text"])
    assert nonzero(result) == expected_counts(sample)
    assert result.total == sum(expected_counts(sample).values()) == len(sample["pii"])


def test_counts_hold_numbers_only_and_known_class_names() -> None:
    result = redact("a@b.example.test 9876543210 PAN ABCDE1234F")
    assert set(result.counts) <= {*STRUCTURED, "name", "address"}
    assert all(isinstance(v, int) for v in result.counts.values())
    assert nonzero(result) == {"email": 1, "phone": 1, "pan": 1}


def test_two_of_the_same_class_count_twice() -> None:
    assert nonzero(redact("a@b.example.test and c@d.example.test")) == {"email": 2}


def test_clean_text_has_zero_total() -> None:
    result = redact("Hello, where is my order 4410?")
    assert result.total == 0 and result.text == "Hello, where is my order 4410?"


def test_empty_text_is_fine() -> None:
    result = redact("")
    assert result.text == "" and result.total == 0


def test_redaction_is_immutable() -> None:
    result = redact("hi")
    with pytest.raises(dataclasses.FrozenInstanceError):
        result.text = "x"  # type: ignore[misc]


# 6. idempotent


@pytest.mark.parametrize("sample", POSITIVES + NEGATIVES, ids=ids(POSITIVES + NEGATIVES))
def test_redacting_twice_equals_redacting_once(sample: dict[str, Any]) -> None:
    once = redact(sample["text"])
    twice = redact(once.text)
    assert twice.text == once.text
    assert twice.total == 0


# 7. mask_pii wrapper


def test_mask_pii_is_the_engine_text() -> None:
    from zyrox.guardrails import mask_pii

    for sample in POSITIVES + NEGATIVES:
        assert mask_pii(sample["text"]) == redact(sample["text"]).text


def test_mask_pii_keeps_both_import_paths() -> None:
    from zyrox.guardrails import mask_pii as from_package
    from zyrox.guardrails.pii import mask_pii as from_module
    from zyrox.guardrails.redact import mask_pii as from_engine

    assert from_package("a@b.test") == from_module("a@b.test") == from_engine("a@b.test")


def test_mask_pii_keeps_the_format_the_classifier_tests_rely_on() -> None:
    from zyrox.guardrails import mask_pii

    text = "order 4410 cost Rs 42,990 card 4111-1111-1111-1111 call +91 98000 00042 a@b.test"
    masked = mask_pii(text)
    assert "order 4410 cost Rs 42,990" in masked
    assert masked.endswith("**********42 a***@b***.test") and "1111-1111" not in masked


# 8. known_names belongs to PR b: accepted, keyword-only, no effect required yet


def test_known_names_is_accepted_and_does_not_break_structured_masking() -> None:
    result = redact("call 9876543210 now", known_names=["Zed Demo", "Q Example"])
    assert result.text.startswith("call ********10")
    assert result.counts.get("phone") == 1


def test_known_names_empty_equals_default() -> None:
    text = "mail a@b.example.test or 9876543210"
    assert redact(text, known_names=()) == redact(text)
    assert redact(text, known_names=[]) == redact(text)


def test_known_names_is_keyword_only() -> None:
    with pytest.raises(TypeError):
        redact("hi", ["Zed Demo"])  # type: ignore[call-arg]


# 9. hostile input


@pytest.mark.parametrize(
    "text",
    [
        ("1234 " * 10_000)[:50_000],
        ("1-" * 25_000)[:50_000],
        ("9" * 50_000),
        "+" * 25_000 + "9" * 25_000,
    ],
    ids=["digits-spaces", "digits-dashes", "one-long-run", "pluses"],
)
def test_hostile_input_does_not_hang(text: str) -> None:
    start = time.perf_counter()
    result = redact(text)
    assert time.perf_counter() - start < 1.0
    assert isinstance(result.text, str)


# 10. review findings: case, wider separators, and their guard rails


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("PAN abcde1234f ok", "PAN [PAN] ok"),
        ("PAN AbCde1234F ok", "PAN [PAN] ok"),
        ("IFSC hdfx0001234 ok", "IFSC [IFSC] ok"),
        ("IFSC Mnop0abc123 ok", "IFSC [IFSC] ok"),
    ],
)
def test_lower_and_mixed_case_pan_and_ifsc_are_tokens(text: str, expected: str) -> None:
    result = redact(text)
    assert result.text == expected
    assert result.total == 1


@pytest.mark.parametrize(
    ("text", "expected", "raw"),
    [
        ("call 98765  43210 now", "call ********10 now", "98765"),
        ("call 98765   43210 now", "call ********10 now", "98765"),
        ("call 98765.43210 now", "call ********10 now", "98765"),
        ("call (022) 2345 6789 now", "call *********89 now", "2345"),
        ("call (022)23456789 now", "call *********89 now", "2345"),
        ("Aadhaar 1234  5678  9012 ok", "Aadhaar [AADHAAR] ok", "5678"),
    ],
)
def test_wider_separators_are_masked_and_the_raw_value_is_gone(
    text: str, expected: str, raw: str
) -> None:
    result = redact(text)
    assert result.text == expected
    assert raw not in result.text
    assert result.total == 1


@pytest.mark.parametrize(
    "text",
    [
        "Orders 1234567  and 7654321 are late",
        "Orders 482913  771204 are late",
        "AWB 12345678  AWB 87654321",
        "Shipped 14/12/2026 10:30:45 today",
        "At 2026-12-14 10:30 it left",
        "Total 1234.50 and 98765.43 per unit",
        "Rs 4410.50  Rs 5500.25",
    ],
)
def test_wider_separators_do_not_eat_amounts_ids_dates_or_decimals(text: str) -> None:
    result = redact(text)
    assert result.text == text
    assert result.total == 0


@pytest.mark.parametrize(
    "text",
    [
        "PAN abcde1234f and call 98765  43210",
        "call (022) 2345 6789 or 98765.43210, Aadhaar 1234  5678  9012, IFSC hdfx0001234",
    ],
)
def test_redacting_the_wider_forms_twice_equals_once(text: str) -> None:
    once = redact(text)
    assert once.total >= 2
    twice = redact(once.text)
    assert twice.text == once.text
    assert twice.total == 0


@pytest.mark.parametrize(
    "text",
    [("1 " * 25_000), ("x." * 25_000), ("1  " * 16_667)[:50_000], ("1." * 25_000)],
    ids=["one-space-pairs", "x-dot-pairs", "one-double-space", "one-dot-pairs"],
)
def test_hostile_wide_separators_do_not_hang(text: str) -> None:
    start = time.perf_counter()
    result = redact(text)
    assert time.perf_counter() - start < 1.0
    assert isinstance(result.text, str)


# 11. review round 2: NBSP, tab, newline and spaced-hyphen separators, cue spellings

NBSP = "\u00a0"


@pytest.mark.parametrize(
    ("text", "expected", "raw"),
    [
        (f"call 98765{NBSP}43210 now", "call ********10 now", "98765"),
        ("call 98765\t43210 now", "call ********10 now", "98765"),
        ("call 98765 - 43210 now", "call ********10 now", "98765"),
        (f"Aadhaar 1234{NBSP}5678{NBSP}9012 ok", "Aadhaar [AADHAAR] ok", "5678"),
        ("Aadhaar 1234\t5678\t9012 ok", "Aadhaar [AADHAAR] ok", "5678"),
        ("aadhaar 1234\n5678\n9012", "aadhaar [AADHAAR]", "5678"),
        ("aadhaar 1234 5678 9012", "aadhaar [AADHAAR]", "5678"),
        ("adhaar 1234 5678 9012", "adhaar [AADHAAR]", "5678"),
        ("Aadhar 1234 5678 9012", "Aadhar [AADHAAR]", "5678"),
    ],
)
def test_nbsp_tab_newline_and_spaced_hyphen_forms_are_masked(
    text: str, expected: str, raw: str
) -> None:
    result = redact(text)
    assert raw not in result.text
    assert result.text == expected
    assert result.total == 1


@pytest.mark.parametrize("text", ["adhaar 1234 5678 9012", "Aadhar 1234 5678 9012"])
def test_misspelled_aadhaar_cues_are_counted_as_aadhaar(text: str) -> None:
    assert nonzero(redact(text)) == {"aadhaar": 1}


@pytest.mark.parametrize(
    "text",
    [
        "Tickets 12345\n67890 are two cases",
        "Shipped on 14/12/2026\n10:30:45 from the hub",
        "Invoice INV-2026-1207 and PO 4410-22 raised",
    ],
)
def test_lines_dates_times_and_short_invoice_ids_are_not_joined(text: str) -> None:
    result = redact(text)
    assert result.text == text
    assert result.total == 0


def test_a_00_country_prefix_phone_is_masked_keeping_the_last_two() -> None:
    # Relax to "masked, no raw digits" if the number is taken by the card path (14 digits).
    result = redact("call 0091 98765 43210 now")
    assert result.text == "call ************10 now"
    assert result.total == 1


def test_a_00_country_prefix_phone_leaves_no_raw_digits() -> None:
    out = redact("call 0091 98765 43210 now").text
    assert "98765" not in out and "43210" not in out and not BIG_RUN.search(out)


@pytest.mark.parametrize(
    "text",
    [
        f"call 98765{NBSP}43210 and 98765 - 43211",
        "call 98765\t43210, Aadhaar 1234\t5678\t9012",
        "aadhaar 1234\n5678\n9012 and Aadhar 2345 6789 0123",
        "adhaar 1234 5678 9012",
    ],
)
def test_redacting_the_new_forms_twice_equals_once(text: str) -> None:
    once = redact(text)
    assert once.total >= 1
    twice = redact(once.text)
    assert twice.text == once.text
    assert twice.total == 0


@pytest.mark.parametrize(
    "text",
    [
        (NBSP * 50_000),
        (f"1{NBSP}" * 25_000),
        ("1\t" * 25_000),
        ("\t" * 50_000),
        ("1\n" * 25_000),
        ("\n" * 50_000),
        ("aadhaar " + "1234\n" * 10_000)[:50_000],
        ("aadhaar " + f"1234{NBSP}" * 10_000)[:50_000],
        ("aadhaar" + "\t" * 49_000),
    ],
    ids=[
        "nbsp-only",
        "digit-nbsp",
        "digit-tab",
        "tabs-only",
        "digit-newline",
        "newlines-only",
        "aadhaar-newline-groups",
        "aadhaar-nbsp-groups",
        "aadhaar-tabs",
    ],
)
def test_hostile_nbsp_tab_and_newline_input_does_not_hang(text: str) -> None:
    start = time.perf_counter()
    result = redact(text)
    assert time.perf_counter() - start < 1.0
    assert isinstance(result.text, str)
