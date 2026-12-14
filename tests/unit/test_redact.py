"""The redaction engine for structured personal data (RED-AUDIT PR a, ADR-0024 draft).

Written from the plan and Ajit's decisions of 2026-12-14, not from the code:
- email, UPI, phone, card, Aadhaar, PAN, IFSC and account number are found and masked;
- Aadhaar, PAN, UPI and IFSC become whole tokens ([AADHAAR] [PAN] [UPI] [IFSC]), nothing kept;
- email, phone, account and card keep today's formats (phone/account: stars + last 2, card: last 4);
- names and addresses (RED-AUDIT PR b, decisions of 2026-12-14) are in the second half of this
  file: heuristics only, no NER; tokens [NAME] and [ADDRESS]; a PIN code is hidden only with a
  cue word or inside an address.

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


def run(sample: dict[str, Any]) -> Redaction:
    """Redact a fixture sample, passing its optional known_names."""
    return redact(sample["text"], known_names=sample.get("known_names", ()))


def expected_counts(sample: dict[str, Any]) -> dict[str, int]:
    return dict(Counter(item["class"] for item in sample["pii"]))


def nonzero(redaction: Redaction) -> dict[str, int]:
    return {k: v for k, v in redaction.counts.items() if v}


# 1. the original sensitive string never survives


@pytest.mark.parametrize("sample", POSITIVES, ids=ids(POSITIVES))
def test_masked_output_never_contains_the_original_sensitive_string(sample: dict[str, Any]) -> None:
    out = run(sample).text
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
    hidden = sum(1 for s, i in items if i["expected"] in run(s).text)
    assert hidden / len(items) >= RECALL_FLOOR, f"{cls}: {hidden}/{len(items)}"


@pytest.mark.parametrize("sample", POSITIVES, ids=ids(POSITIVES))
def test_every_value_becomes_its_expected_mask_or_token(sample: dict[str, Any]) -> None:
    out = run(sample).text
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
                assert token in run(sample).text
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
    out = run(sample).text
    for keep in sample["keep"]:
        assert keep in out


# 5. counts


@pytest.mark.parametrize("sample", POSITIVES, ids=ids(POSITIVES))
def test_counts_per_class_are_exact_and_total_is_their_sum(sample: dict[str, Any]) -> None:
    result = run(sample)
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
    once = run(sample)
    twice = redact(once.text, known_names=sample.get("known_names", ()))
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


# 8. known_names: accepted and keyword-only (its behaviour is tested in section 13)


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


# ================================================================================================
# RED-AUDIT PR b: names, addresses, PIN codes, Hinglish and Devanagari (heuristics only, no NER)
#
# Rules these tests pin down (the coder implements exactly these; there is no NER):
#   tokens        a name becomes "[NAME]", an address or a cued PIN becomes "[ADDRESS]"; the cue
#                 word stays, only the personal part is replaced; counts keys are "name" and
#                 "address".
#   name word     a capital letter plus one or more lowercase letters (Asha, Qureshi); one-
#                 letter initials and "A***" mask remnants are not name words. A name is 1 to 3
#                 name words on the same line as its cue (a name never runs over a newline).
#   cues          greetings Dear/Hi/Hello/Hey/Namaste/Namaskar + name; "my name is" and "mera
#                 naam" + name; "name:" / "customer name:" / "naam:" + name; honorifics Mr Mrs
#                 Ms Miss Shri Smt Sri Dr Prof (with or without a dot) + name; "Regards," "Best
#                 regards," "Warm regards," "Thanks," "Thanks and regards," "Dhanyavad," + name
#                 on the same line or on the next line; "<Name> ji" (Hinglish). Devanagari has
#                 no capitals: after "मेरा नाम", "श्री", "श्रीमती", "नमस्ते" take up to 3 words
#                 and stop at a stop word (है हैं ने को का की के से और जी में पर) or at
#                 punctuation.
#   not a name    stop list, case-insensitive, for the words after a cue: customer, valued, sir,
#                 madam, sir/madam, team, support, desk, care, service, sales, admin, helpdesk,
#                 billing, accounts, everyone, all, there, friend, user; for the "ji" cue also
#                 haan, nahi, yes, ok, okay, theek, accha, bilkul; Devanagari: ग्राहक, सर, मैडम,
#                 टीम. A cue followed by a lowercase word masks nothing.
#   known_names   the sender display name and the matched customer name; whole word, case-
#                 insensitive, any run of whitespace between the parts matches, longest name
#                 first, regex characters are literal, blank entries are ignored and the rest is
#                 stripped; a name inside a longer word is never touched; the tokens [NAME]
#                 [ADDRESS] are never masked.
#   address       (a) after a label (address, delivery address, shipping address, ship to,
#                 deliver to, pata, पता, with an optional colon or dash) everything up to the
#                 end of the span; (b) a start cue followed by an id that holds a digit and is
#                 not followed by a percent sign (flat, house, house no, door no, plot, room,
#                 shop, building, bldg), and everything up to the end of the span. A span ends
#                 at a newline, the end of the text, or a full stop followed by a space, except
#                 after an abbreviation (opp, nr, no, h, rd, st, bldg, apt, sec). Inside a span
#                 near, opp., road, nagar, colony, sector and the PIN need no cue of their own.
#                 "near the station" alone is never an address.
#   PIN           exactly six digits (ASCII or Devanagari) within 12 non-digit characters after
#                 pin, pincode, pin code, पिन, पिन कोड (any case) become "[ADDRESS]"; a bare six
#                 digit number is never touched. Inside an address span the PIN belongs to that
#                 one address.
#   precedence    structured classes are masked first and never become a name; a name or address
#                 that is already a token is not masked again (a second pass counts zero, also
#                 for "Delivery address: [ADDRESS]").
# ================================================================================================

NAME_CLASSES = ("name", "address")
LONG = 50_000


def items_of(cls: str) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    return [(s, i) for s in POSITIVES for i in s["pii"] if i["class"] == cls]


# 12. recall and exact masks from the samples


@pytest.mark.parametrize("cls", NAME_CLASSES)
def test_recall_for_names_and_addresses_is_at_least_80_percent(cls: str) -> None:
    items = items_of(cls)
    assert len(items) >= 12, f"fixture has too few {cls} samples"
    hidden = 0
    for sample, item in items:
        out = run(sample).text
        hidden += item["expected"] in out and item["value"] not in out
    assert hidden / len(items) >= 0.80, f"{cls}: {hidden}/{len(items)}"


def test_names_and_addresses_use_whole_tokens() -> None:
    for cls, token in (("name", "[NAME]"), ("address", "[ADDRESS]")):
        for sample, item in items_of(cls):
            assert item["expected"] == token
            assert token in run(sample).text


@pytest.mark.parametrize("cls", NAME_CLASSES)
def test_counts_report_names_and_addresses_by_class(cls: str) -> None:
    for sample, _ in items_of(cls):
        assert run(sample).counts.get(cls) == expected_counts(sample)[cls], sample["id"]


def test_the_hinglish_and_devanagari_samples_all_pass_with_exact_counts() -> None:
    hinglish = [s for s in POSITIVES if s["lang"] == "hinglish"]
    hindi = [s for s in POSITIVES if s["lang"] == "hi"]
    assert len(hinglish) >= 14 and len(hindi) >= 3
    for sample in hinglish + hindi:
        assert nonzero(run(sample)) == expected_counts(sample), sample["id"]


def test_a_text_with_a_name_and_a_phone_counts_both() -> None:
    result = redact("Dear Bhavna Reddy, we called 9811122233 twice.")
    assert result.text == "Dear [NAME], we called ********33 twice."
    assert nonzero(result) == {"name": 1, "phone": 1}
    assert result.total == 2


# 13. known_names: the sender display name and the matched customer name


def test_a_known_name_is_masked_case_insensitively_every_time() -> None:
    result = redact("meera iyer and MEERA IYER and Meera Iyer wrote", known_names=["Meera Iyer"])
    assert result.text == "[NAME] and [NAME] and [NAME] wrote"
    assert result.counts.get("name") == 3


def test_a_known_name_is_masked_as_a_whole_word_only() -> None:
    text = "Annual plan: Ann said hello, Anne too, Joann left, Annabel stayed."
    result = redact(text, known_names=["Ann"])
    assert result.text == "Annual plan: [NAME] said hello, Anne too, Joann left, Annabel stayed."
    assert result.counts.get("name") == 1


@pytest.mark.parametrize("text", ["Hannah arrived", "Rani Annan", "Banner Ann_Marie", "Ann9 left"])
def test_a_known_name_inside_a_longer_word_is_not_masked(text: str) -> None:
    result = redact(text, known_names=["Ann"])
    assert result.text == text
    assert result.counts.get("name", 0) == 0


def test_a_known_name_with_several_parts_matches_across_any_whitespace() -> None:
    result = redact("Meera   Iyer sent it; Meera\tIyer again", known_names=["Meera Iyer"])
    assert result.text == "[NAME] sent it; [NAME] again"
    assert result.counts.get("name") == 2


def test_only_the_first_part_of_a_known_name_is_not_masked() -> None:
    text = "Meera sent it"
    assert redact(text, known_names=["Meera Iyer"]).text == text


def test_several_known_names_are_all_masked() -> None:
    result = redact("Asha Verma met Kabir Sethi", known_names=["Asha Verma", "Kabir Sethi"])
    assert result.text == "[NAME] met [NAME]"
    assert result.counts.get("name") == 2


def test_the_longest_known_name_wins_and_counts_once() -> None:
    result = redact("Asha Verma wrote", known_names=["Asha", "Asha Verma"])
    assert result.text == "[NAME] wrote"
    assert result.counts.get("name") == 1


def test_a_known_name_followed_by_an_apostrophe_or_a_full_stop_is_masked() -> None:
    result = redact("Asha's order, sent by Asha.", known_names=["Asha"])
    assert result.text == "[NAME]'s order, sent by [NAME]."
    assert result.counts.get("name") == 2


def test_known_names_ignore_blank_entries_and_strip_spaces() -> None:
    assert redact("nothing here", known_names=["", "   "]).text == "nothing here"
    assert redact("Asha Verma wrote", known_names=["  Asha Verma "]).text == "[NAME] wrote"


def test_known_names_are_literal_text_not_a_pattern() -> None:
    assert redact("hello world", known_names=[".*", "(a+)+", "["]).text == "hello world"
    assert redact("hello A+B and AAB", known_names=["A+B"]).text == "hello [NAME] and AAB"


def test_a_known_name_in_devanagari_is_masked() -> None:
    result = redact("राहुल वर्मा ने लिखा", known_names=["राहुल वर्मा"])
    assert result.text == "[NAME] ने लिखा"
    assert result.counts.get("name") == 1


def test_a_known_name_that_is_also_a_cue_name_counts_once() -> None:
    result = redact("Dear Asha Verma, hello", known_names=["Asha Verma"])
    assert result.text == "Dear [NAME], hello"
    assert result.counts.get("name") == 1


def test_a_known_name_inside_an_email_is_not_a_second_hit() -> None:
    result = redact("mail asha@mail.example.test", known_names=["asha"])
    assert result.text == "mail a***@m***.example.test"
    assert nonzero(result) == {"email": 1}


def test_known_names_work_without_any_cue_word() -> None:
    result = redact("the parcel for kabir sethi is late", known_names=["Kabir Sethi"])
    assert result.text == "the parcel for [NAME] is late"


def test_known_names_may_be_a_list_or_a_tuple() -> None:
    text = "Asha Verma wrote"
    assert redact(text, known_names=("Asha Verma",)) == redact(text, known_names=["Asha Verma"])


def test_without_known_names_a_bare_name_is_left_alone() -> None:
    text = "the parcel for Kabir Sethi is late"
    assert redact(text).text == text


def test_known_names_do_not_change_text_that_does_not_hold_them() -> None:
    text = "Order 4410 is late, call 9876543210"
    assert redact(text, known_names=["Asha Verma"]).text == redact(text).text


# 14. name cues, exact masks


@pytest.mark.parametrize("greeting", ["Dear", "Hi", "Hello", "Hey", "Namaste", "Namaskar"])
def test_a_greeting_cue_masks_one_to_three_name_words(greeting: str) -> None:
    assert redact(f"{greeting} Arjun Rao, thanks").text == f"{greeting} [NAME], thanks"
    assert redact(f"{greeting} Arjun, thanks").text == f"{greeting} [NAME], thanks"
    assert redact(f"{greeting} Arjun Kumar Rao, thanks").text == f"{greeting} [NAME], thanks"


@pytest.mark.parametrize(
    "honorific",
    ["Mr.", "Mr", "Mrs.", "Ms", "Miss", "Shri", "Smt.", "Sri", "Dr.", "Prof."],
)
def test_an_honorific_cue_keeps_the_title_and_masks_the_name(honorific: str) -> None:
    result = redact(f"We spoke to {honorific} Arjun Rao yesterday")
    assert result.text == f"We spoke to {honorific} [NAME] yesterday"
    assert result.counts.get("name") == 1


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("My name is Neha Kulkarni.", "My name is [NAME]."),
        ("my name is Neha Kulkarni and I need help", "my name is [NAME] and I need help"),
        ("Mera naam Rohan Gupta hai", "Mera naam [NAME] hai"),
        ("mera naam Rohan hai, order 4410", "mera naam [NAME] hai, order 4410"),
        ("Naam: Rohan Gupta\nOrder 4410", "Naam: [NAME]\nOrder 4410"),
        ("Name: Farah Ansari\nOrder 4410", "Name: [NAME]\nOrder 4410"),
        ("Customer name: Farah Ansari", "Customer name: [NAME]"),
    ],
)
def test_self_introduction_and_name_field_cues(text: str, expected: str) -> None:
    result = redact(text)
    assert result.text == expected
    assert result.counts.get("name") == 1


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Regards,\nPriya Nair", "Regards,\n[NAME]"),
        ("Regards, Priya Nair", "Regards, [NAME]"),
        ("Best regards,\nPriya Nair\n", "Best regards,\n[NAME]\n"),
        ("Warm regards, Priya Nair", "Warm regards, [NAME]"),
        ("Thanks,\nPriya Nair", "Thanks,\n[NAME]"),
        ("Thanks and regards,\nPriya Nair", "Thanks and regards,\n[NAME]"),
        (
            "Please help.\n\nThanks,\nPriya Nair\nOrder 4410",
            "Please help.\n\nThanks,\n[NAME]\nOrder 4410",
        ),
        ("Dhanyavad,\nGeeta Rawat", "Dhanyavad,\n[NAME]"),
    ],
)
def test_a_signature_block_after_a_regards_line_is_masked(text: str, expected: str) -> None:
    result = redact(text)
    assert result.text == expected
    assert result.counts.get("name") == 1


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Kunal ji, aapka order kal aayega", "[NAME] ji, aapka order kal aayega"),
        ("Rohan Gupta ji, aapka order aa gaya", "[NAME] ji, aapka order aa gaya"),
        ("Namaste Sunil Chopra ji, payment mil gayi", "Namaste [NAME] ji, payment mil gayi"),
        ("aap Kunal ji se baat kijiye", "aap [NAME] ji se baat kijiye"),
    ],
)
def test_hinglish_ji_and_namaste_cues(text: str, expected: str) -> None:
    result = redact(text)
    assert result.text == expected
    assert result.counts.get("name") == 1


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("मेरा नाम राहुल वर्मा है", "मेरा नाम [NAME] है"),
        ("श्री सुरेश यादव ने रिफंड मांगा", "श्री [NAME] ने रिफंड मांगा"),
        ("श्रीमती गीता देवी को ईमेल भेजा", "श्रीमती [NAME] को ईमेल भेजा"),
        ("नमस्ते अनीता जोशी जी, आपका रिफंड हो गया", "नमस्ते [NAME] जी, आपका रिफंड हो गया"),
    ],
)
def test_devanagari_name_cues(text: str, expected: str) -> None:
    result = redact(text)
    assert result.text == expected
    assert result.counts.get("name") == 1


def test_two_cued_names_in_one_text_count_twice() -> None:
    result = redact("Dear Asha Verma, cc Mr. Kabir Sethi")
    assert result.text == "Dear [NAME], cc Mr. [NAME]"
    assert result.counts.get("name") == 2


def test_a_name_in_a_greeting_and_in_a_signature_is_masked_in_both() -> None:
    result = redact("Hi Tanvi Joshi,\nplease check.\nRegards,\nPriya Nair")
    assert result.text == "Hi [NAME],\nplease check.\nRegards,\n[NAME]"
    assert result.counts.get("name") == 2


# 15. names: precision (things that look like names but are not)


@pytest.mark.parametrize(
    "text",
    [
        "Dear Customer, your order 4410 has shipped.",
        "Dear Valued Customer, thanks for choosing Zyrox Hexa.",
        "Dear Sir, please refund",
        "Dear Madam, please refund",
        "Dear Sir/Madam, I want a refund",
        "Dear Team, please refund",
        "Hello Support Team, my order is late",
        "Hello Support, my order is late",
        "Hi All, the order is late",
        "Hi there, the order is late",
        "Hello Everyone, the order is late",
        "Hey friend, the order is late",
        "Thanks for the help.\nRegards,\nTeam Support",
        "Regards, Customer Care",
        "Thanks,\nCustomer Care",
        "Best regards,\nZyrox Support Desk",
        "Regards,\nSales Team",
        "Haan ji, theek hai",
        "Nahi ji, abhi nahi",
        "नमस्ते ग्राहक जी, आपका ऑर्डर आ गया है।",
        "नमस्ते सर, आपका ऑर्डर आ गया है।",
        "Your Apple Watch Series 9 and Samsung Galaxy Tab are in stock.",
        "Zyrox Hexa and Acme Traders are companies, Pune and Mumbai are cities.",
        "Please call me about the Diwali Sale in Bengaluru.",
        "Order Confirmation: Blue Widget Pro",
        "Please deliver near the station before noon.",
        "Monday Tuesday January February are plain words.",
    ],
)
def test_things_that_look_like_names_but_are_not_are_left_alone(text: str) -> None:
    result = redact(text)
    assert result.text == text
    assert result.total == 0


@pytest.mark.parametrize(
    "text",
    ["Dear customer, hello", "my name is not on the list", "Regards, thanks again"],
)
def test_a_cue_followed_by_lowercase_words_masks_nothing(text: str) -> None:
    assert redact(text).text == text


def test_initials_and_mask_remnants_are_not_name_words() -> None:
    result = redact("Dear Asha@mail.example.test, hi")
    assert result.text == "Dear A***@m***.example.test, hi"
    assert nonzero(result) == {"email": 1}


def test_structured_values_after_a_name_cue_keep_their_own_class() -> None:
    result = redact("Dear Asha, call 9876543210 or pay invented.name@okaxis")
    assert result.text == "Dear [NAME], call ********10 or pay [UPI]"
    assert nonzero(result) == {"name": 1, "phone": 1, "upi": 1}


def test_a_pan_after_a_name_cue_is_a_pan_not_a_name() -> None:
    result = redact("Dear Asha Verma, PAN ABCDE1234F")
    assert result.text == "Dear [NAME], PAN [PAN]"
    assert nonzero(result) == {"name": 1, "pan": 1}


# 16. addresses and PIN codes, exact masks


@pytest.mark.parametrize(
    "label",
    [
        "Address:",
        "address -",
        "Delivery address:",
        "Shipping address:",
        "Ship to:",
        "Deliver to",
        "Pata:",
        "पता:",
    ],
)
def test_a_label_masks_the_rest_of_the_line_as_one_address(label: str) -> None:
    result = redact(f"{label} Flat 12, Lotus Heights, Pune 411001\nOrder 4410")
    assert result.text == f"{label} [ADDRESS]\nOrder 4410"
    assert nonzero(result) == {"address": 1}


def test_a_label_masks_an_address_that_has_no_start_cue_word() -> None:
    text = "Delivery address: 7th Floor, Green Court, Ring Road, Surat 395007\nOrder 4410"
    result = redact(text)
    assert result.text == "Delivery address: [ADDRESS]\nOrder 4410"
    assert nonzero(result) == {"address": 1}


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            "I live at Flat 402, Sunrise Heights, Lake Road, Pune 411001. Please update it.",
            "I live at [ADDRESS]. Please update it.",
        ),
        (
            "Courier to House No. 12, Shanti Nagar, near Old Mill, Nashik 422001. Thank you.",
            "Courier to [ADDRESS]. Thank you.",
        ),
        (
            "Our home: Plot 18, Sector 9, Vashi Colony, Navi Mumbai 400703.\nPlease confirm.",
            "Our home: [ADDRESS].\nPlease confirm.",
        ),
        (
            "Visit us at Shop 14, Opp. City Mall, Station Road, Jaipur 302001.",
            "Visit us at [ADDRESS].",
        ),
        (
            "Send it to Door No 3-4, Rose Colony, Near Water Tank, Hyderabad 500081.",
            "Send it to [ADDRESS].",
        ),
        (
            "Delivery ke liye House 7, Shanti Colony, Opp. Green Park, Indore. Shukriya.",
            "Delivery ke liye [ADDRESS]. Shukriya.",
        ),
        ("Room 5, Hostel Block C, Campus Lane, Pune", "[ADDRESS]"),
        ("पता: फ्लैट 12, गांधी नगर, पुणे 411001", "पता: [ADDRESS]"),
    ],
)
def test_an_address_with_a_start_cue_becomes_one_token(text: str, expected: str) -> None:
    result = redact(text)
    assert result.text == expected
    assert nonzero(result) == {"address": 1}


def test_an_address_and_a_phone_in_one_text_are_both_masked() -> None:
    text = "Deliver to Flat 9B, Palm Society, Sector 21, Noida 201301. Call 9811144455 now."
    result = redact(text)
    assert result.text == "Deliver to [ADDRESS]. Call ********55 now."
    assert nonzero(result) == {"address": 1, "phone": 1}


def test_the_pin_inside_an_address_is_not_counted_again() -> None:
    result = redact("Flat 12, Lotus Heights, Pune 411001.")
    assert result.text == "[ADDRESS]."
    assert result.counts.get("address") == 1


def test_an_address_and_a_separate_pin_sentence_count_twice() -> None:
    result = redact("Flat 12, Lotus Heights, Pune. My pin is 560034.")
    assert result.text == "[ADDRESS]. My pin is [ADDRESS]."
    assert result.counts.get("address") == 2


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("pin 411001", "pin [ADDRESS]"),
        ("PIN: 110011", "PIN: [ADDRESS]"),
        ("Pincode 411045 please", "Pincode [ADDRESS] please"),
        ("My pin code is 411045, ok", "My pin code is [ADDRESS], ok"),
        ("PIN code: 560001.", "PIN code: [ADDRESS]."),
        ("Mera pincode 560034 hai", "Mera pincode [ADDRESS] hai"),
        ("मेरा पिन कोड 380015 है", "मेरा पिन कोड [ADDRESS] है"),
        ("पिन 380015", "पिन [ADDRESS]"),
        ("पिन ३८००१५", "पिन [ADDRESS]"),
    ],
)
def test_a_six_digit_pin_with_a_cue_word_is_masked(text: str, expected: str) -> None:
    result = redact(text)
    assert result.text == expected
    assert nonzero(result) == {"address": 1}


@pytest.mark.parametrize(
    "text",
    [
        "Ticket 560034 is open",
        "Order number 482913 is late",
        "Reference 411001 was closed",
        "Your code is 482913",
        "Total 411001 units shipped",
        "pin 1234 is your bank PIN",
        "pin 4110011 is seven digits",
        "my pin is secret",
        "Pin the note on the board",
        "Push pin 12 pieces",
    ],
)
def test_a_six_digit_number_without_a_pin_cue_is_not_touched(text: str) -> None:
    result = redact(text)
    assert result.text == text
    assert result.total == 0


@pytest.mark.parametrize(
    "text",
    [
        "Please deliver near the station before noon.",
        "Flat 20% off on all chargers this week.",
        "Plot twist: order 4410 arrived early.",
        "I bought a flat screen TV",
        "Our stores are in Pune, Mumbai and Delhi; Bangalore ships in two days.",
        "The retail sector grew, near the market it is busy",
        "House of cards is on tonight",
        "Opposite results are expected on Station Road",
        "Visit the shop near the road",
        "Mumbai 400001 is a city code",
    ],
)
def test_places_and_cue_words_without_a_street_pattern_are_not_addresses(text: str) -> None:
    result = redact(text)
    assert result.text == text
    assert result.total == 0


@pytest.mark.parametrize("text", ["Address:", "Delivery address:\n", "Ship to"])
def test_an_address_label_with_nothing_after_it_is_left_alone(text: str) -> None:
    assert redact(text).total == 0


def test_a_start_cue_address_does_not_swallow_the_next_line() -> None:
    result = redact("Flat 12, Lotus Heights, Pune\nOrder 4410 is late")
    assert result.text == "[ADDRESS]\nOrder 4410 is late"


# 17. names and addresses: idempotency, tokens, precedence


@pytest.mark.parametrize(
    "text",
    [
        "Dear Asha Verma, your refund is approved.",
        "Thanks,\nPriya Nair",
        "Delivery address: Flat 12, Lotus Heights, Pune 411001\nOrder 4410",
        "Flat 12, Lotus Heights, Pune 411001. Call 9876543210",
        "My pin code is 411045",
        "मेरा नाम राहुल वर्मा है",
        "पता: फ्लैट 12, गांधी नगर, पुणे 411001",
        "Kunal ji, aapka order kal aayega",
    ],
)
def test_redacting_names_and_addresses_twice_equals_once(text: str) -> None:
    once = redact(text)
    assert once.total >= 1
    twice = redact(once.text)
    assert twice.text == once.text
    assert twice.total == 0


def test_the_known_names_pass_is_idempotent() -> None:
    names = ["Asha Verma", "Kabir Sethi"]
    once = redact("Asha Verma wrote to Kabir Sethi", known_names=names)
    twice = redact(once.text, known_names=names)
    assert twice.text == once.text and twice.total == 0


def test_the_tokens_are_never_matched_by_a_known_name_called_name() -> None:
    once = redact("Dear Asha, hello", known_names=["Name", "Address"])
    assert once.text == "Dear [NAME], hello"
    assert redact(once.text, known_names=["Name", "Address"]).text == once.text


def test_total_counts_names_and_addresses_with_the_other_classes() -> None:
    result = redact("Dear Asha Verma, pin 411001, call 9876543210, PAN ABCDE1234F")
    assert nonzero(result) == {"name": 1, "address": 1, "phone": 1, "pan": 1}
    assert result.total == 4


def test_the_existing_mask_formats_are_unchanged_by_the_new_classes() -> None:
    text = "order 4410 cost Rs 42,990 card 4111-1111-1111-1111 call +91 98000 00042 a@b.test"
    out = redact(text).text
    assert out.endswith("**********42 a***@b***.test")
    assert "order 4410 cost Rs 42,990" in out


def test_counts_for_names_and_addresses_hold_class_names_and_ints_only() -> None:
    result = redact("Dear Asha Verma, Flat 12, Lotus Heights, Pune 411001.")
    assert set(result.counts) <= {*STRUCTURED, "name", "address"}
    assert all(isinstance(v, int) for v in result.counts.values())
    assert "Asha" not in repr(result.counts) and "Lotus" not in repr(result.counts)


# 18. hostile input for the new rules: 50,000 characters in under one second


def _timed(text: str, **kwargs: Any) -> None:
    start = time.perf_counter()
    result = redact(text, **kwargs)
    assert time.perf_counter() - start < 1.0
    assert isinstance(result.text, str)


@pytest.mark.parametrize(
    "text",
    [
        "Dear " + "Aa " * (LONG // 3),
        "Dear " + "Aa" * (LONG // 2),
        "Hi " + "Ab Cd " * (LONG // 6),
        "Mr. " * (LONG // 4),
        "Dr " * (LONG // 3),
        "Regards,\n" + "Xx " * (LONG // 3),
        "Regards,\n" * (LONG // 9),
        "Thanks, " * (LONG // 8),
        "Mera naam " + "Ab " * (LONG // 3),
        "my name is " * (LONG // 11),
        "Name: " * (LONG // 6),
        "Kunal ji " * (LONG // 9),
        "Ab " * (LONG // 3) + "ji",
        "Aa " * (LONG // 3),
        "A " * (LONG // 2),
        "ji " * (LONG // 3),
        "मेरा नाम " + "रा " * (LONG // 3),
        "श्री " * (LONG // 4),
        "नमस्ते " * (LONG // 7),
        "प" * LONG,
    ],
    ids=[
        "dear-capital-words",
        "dear-one-long-word",
        "hi-pairs",
        "mr-repeated",
        "dr-repeated",
        "regards-long-line",
        "regards-repeated",
        "thanks-repeated",
        "mera-naam-long",
        "my-name-is-repeated",
        "name-colon-repeated",
        "ji-repeated",
        "capital-words-then-ji",
        "capital-words-no-cue",
        "single-capitals",
        "ji-lowercase",
        "devanagari-name-long",
        "shri-repeated",
        "namaste-repeated",
        "devanagari-one-long-word",
    ],
)
def test_hostile_name_input_does_not_hang(text: str) -> None:
    _timed(text)


@pytest.mark.parametrize(
    "text",
    [
        "Flat 1, " * (LONG // 8),
        "Flat 1 " * (LONG // 7),
        "Plot 9, near road, " * (LONG // 19),
        "address: " * (LONG // 9),
        "Address:" + " " * LONG,
        "Delivery address: " + "a, " * (LONG // 3),
        "Ship to " * (LONG // 8),
        "pin " * (LONG // 4),
        "pin " + "1" * LONG,
        "pin 12345 " * (LONG // 10),
        "pincode" + " " * LONG,
        "पिन " * (LONG // 4),
        "पता: " * (LONG // 5),
        "Flat 12, " + "Opp. " * (LONG // 5),
        "Room " + "9" * LONG,
        "opp. no. h. rd. st. " * (LONG // 20),
        "Flat 1, near road. " * (LONG // 19),
        "\n".join(["Flat 1, Lake Road"] * (LONG // 18)),
    ],
    ids=[
        "flat-commas",
        "flat-spaces",
        "plot-near-road",
        "address-label-repeated",
        "label-then-spaces",
        "label-long-line",
        "ship-to-repeated",
        "pin-repeated",
        "pin-then-long-digits",
        "pin-five-digits",
        "pincode-then-spaces",
        "devanagari-pin-repeated",
        "devanagari-label-repeated",
        "opp-repeated",
        "room-long-digits",
        "abbreviations",
        "sentences",
        "many-lines",
    ],
)
def test_hostile_address_input_does_not_hang(text: str) -> None:
    _timed(text)


@pytest.mark.parametrize(
    "text",
    [
        "Asha Verma " * (LONG // 11),
        "a " * (LONG // 2),
        "Asha " + "Verma " * (LONG // 6),
        "Asha  " * (LONG // 6),
        " " * LONG,
        "A" * LONG,
    ],
    ids=["many-matches", "no-matches", "partial-matches", "wide-gaps", "spaces", "one-long-word"],
)
def test_hostile_input_with_known_names_does_not_hang(text: str) -> None:
    _timed(text, known_names=["Asha Verma", "Verma", "Asha  Verma Verma", "Q Example"])


def test_two_hundred_known_names_on_a_long_text_stay_fast() -> None:
    names = [f"Firstname{i} Lastname{i}" for i in range(200)]
    text = ("lorem ipsum Firstname7 Lastname7 dolor " * 1500)[:LONG]
    best = float("inf")
    for _ in range(3):  # best of 3 CPU-time runs: coverage tracing and a busy machine add noise
        start = time.process_time()
        result = redact(text, known_names=names)
        best = min(best, time.process_time() - start)
        assert isinstance(result.text, str)
    assert best < 1.0


def test_a_huge_known_name_does_not_hang() -> None:
    _timed("x " * (LONG // 2), known_names=["x " * 10_000])


def test_everything_at_once_on_hostile_text_does_not_hang() -> None:
    chunk = (
        "Dear Asha Verma, Flat 1, Lake Road, pin 411001, 98765 43210, ABCDE1234F, "
        "a@b.example.test\n"
    )
    _timed((chunk * (LONG // len(chunk) + 1))[:LONG], known_names=["Asha Verma"])


# ================================================================================================
# RED-AUDIT PR b, reviewer findings (tests written from the findings, before the fix)
#
#   F1  after an unambiguous cue a lower-case name is masked (stop list still guards).
#   F2  a name is 1 to 4 name words (a fifth word is left alone).
#   F3  a hyphen inside a name word is part of the word (Mary-Ann, Anne-Marie).
#   F4  an apostrophe inside a name word is part of the word (D'Souza, O'Brien).
#   F5  up to 3 blank lines may sit between a sign-off and the name; a 4th is not joined.
#   F6  an address span continues onto the next line: after a trailing comma, when the label is
#       followed by a newline, and for a second line of the same address; a blank line ends it.
#   F7  a PIN may be written with one space or hyphen inside: 560 001, 560-001.
#   F8  business words after a cue are not names (order, refund, invoice, please, ...).
#   F9  a start cue (flat, room, shop, ...) needs a second address token before it is an address.
#   F10 known_names entries shorter than 3 characters are ignored; a known name that sits inside
#       an already masked token is skipped.
#   F11 known_names is literal: "Rahul Sharma" does not mask a lone "Rahul" (pinned); pass the
#       parts as well to mask lone mentions.
# ================================================================================================


# F1. lower-case names after unambiguous cues


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("hi rahul, help", "hi [NAME], help"),
        ("Dear rahul", "Dear [NAME]"),
        ("my name is rahul sharma and I need help", "my name is [NAME] and I need help"),
        ("Regards,\nrahul", "Regards,\n[NAME]"),
        ("hello asha, where is my parcel", "hello [NAME], where is my parcel"),
    ],
)
def test_a_lower_case_name_after_an_unambiguous_cue_is_masked(text: str, expected: str) -> None:
    result = redact(text)
    assert result.text == expected
    assert result.counts.get("name") == 1


@pytest.mark.parametrize(
    "text",
    ["hi support", "dear customer", "hello team", "hi all", "Dear customer care", "hi there"],
)
def test_the_stop_list_still_guards_lower_case_cues(text: str) -> None:
    result = redact(text)
    assert result.text == text
    assert result.total == 0


# F2. names of up to four words


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Hello Priya Nair Kumar Singh please", "Hello [NAME] please"),
        ("Dear Priya Nair Kumar Singh, thanks", "Dear [NAME], thanks"),
        ("Dr Rahul Sharma Jr is here", "Dr [NAME] is here"),
        ("Dr Rahul Sharma Jr", "Dr [NAME]"),
    ],
)
def test_a_name_may_have_up_to_four_words(text: str, expected: str) -> None:
    result = redact(text)
    assert result.text == expected
    assert result.counts.get("name") == 1


def test_a_fifth_name_word_is_not_masked() -> None:
    result = redact("Hello Asha Verma Kumar Singh Rao please")
    assert result.text == "Hello [NAME] Rao please"
    assert result.counts.get("name") == 1


# F3. hyphen inside a name word


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Dear Mary-Ann Smith", "Dear [NAME]"),
        ("Hi Anne-Marie Joshi", "Hi [NAME]"),
        ("Dear Anne-Marie, thanks", "Dear [NAME], thanks"),
    ],
)
def test_a_hyphen_inside_a_name_word_is_part_of_the_name(text: str, expected: str) -> None:
    result = redact(text)
    assert result.text == expected
    assert result.counts.get("name") == 1


# F4. apostrophe inside a name word


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Dear D'Souza Rahul", "Dear [NAME]"),
        ("Dear O'Brien", "Dear [NAME]"),
        ("Hi O'Brien, thanks", "Hi [NAME], thanks"),
    ],
)
def test_an_apostrophe_inside_a_name_word_is_part_of_the_name(text: str, expected: str) -> None:
    result = redact(text)
    assert result.text == expected
    assert result.counts.get("name") == 1
    assert "Brien" not in result.text and "Souza" not in result.text


# F5. blank lines after a sign-off


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Regards,\n\nRahul Sharma", "Regards,\n\n[NAME]"),
        ("Regards,\n\n\nRahul Sharma", "Regards,\n\n\n[NAME]"),
        ("Thanks,\n\n\n\nRahul Sharma", "Thanks,\n\n\n\n[NAME]"),
        ("Best regards,\n\nRahul Sharma\nOrder 4410", "Best regards,\n\n[NAME]\nOrder 4410"),
    ],
)
def test_up_to_three_blank_lines_after_a_sign_off_are_skipped(text: str, expected: str) -> None:
    result = redact(text)
    assert result.text == expected
    assert result.counts.get("name") == 1


def test_a_fourth_blank_line_after_a_sign_off_is_not_joined() -> None:
    text = "Regards,\n\n\n\n\nRahul Sharma"
    result = redact(text)
    assert result.text == text
    assert result.total == 0


# F6. multi-line addresses


def test_a_second_address_line_is_masked_with_the_first_as_one_address() -> None:
    result = redact("Address: 12 MG Road\nBangalore 560001")
    assert result.text == "Address: [ADDRESS]"
    assert result.counts.get("address") == 1
    assert result.total == 1


def test_a_trailing_comma_continues_the_address_onto_the_next_line() -> None:
    result = redact("Flat 4B, Green Heights,\nMG Road, Pune 411001")
    assert result.text == "[ADDRESS]"
    assert result.counts.get("address") == 1


def test_a_label_followed_by_a_newline_still_masks_the_address_lines() -> None:
    result = redact("Address:\n12 MG Road\nBangalore")
    assert result.text.startswith("Address:")
    assert "[ADDRESS]" in result.text
    for raw in ("12 MG Road", "Bangalore"):
        assert raw not in result.text
    assert result.counts.get("address") == 1


def test_an_ordinary_next_paragraph_after_a_blank_line_is_not_swallowed() -> None:
    result = redact("Address: 12 MG Road, Pune\n\nPlease call me tomorrow about the order.")
    assert result.text == "Address: [ADDRESS]\n\nPlease call me tomorrow about the order."
    assert result.counts.get("address") == 1


def test_a_trailing_comma_does_not_join_across_a_blank_line() -> None:
    result = redact("Flat 4B, Green Heights,\n\nOrder 4410 is late")
    assert "Order 4410 is late" in result.text
    assert "Green Heights" not in result.text


def test_a_plain_next_line_after_an_address_is_still_kept() -> None:
    result = redact("Delivery address: Flat 12, Lotus Heights, Pune 411001\nOrder 4410 is late")
    assert result.text == "Delivery address: [ADDRESS]\nOrder 4410 is late"


def test_redacting_a_multi_line_address_twice_equals_once() -> None:
    once = redact("Address: 12 MG Road\nBangalore 560001")
    twice = redact(once.text)
    assert twice.text == once.text and twice.total == 0


# F7. a PIN with a space or hyphen inside


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("PIN: 560 001", "PIN: [ADDRESS]"),
        ("pin 560-001", "pin [ADDRESS]"),
        ("Pincode 560 001 please", "Pincode [ADDRESS] please"),
    ],
)
def test_a_pin_written_with_a_space_or_hyphen_is_masked(text: str, expected: str) -> None:
    result = redact(text)
    assert result.text == expected
    assert result.counts.get("address") == 1
    assert "560" not in result.text


# F8. business words after a cue are not names


@pytest.mark.parametrize(
    "text",
    [
        "Thanks, Order 123 is delayed",
        "Regards, Invoice attached",
        "Hi Please check my refund",
        "Hello Refund team",
        "Name: Invoice 55",
        "Hello Mumbai office",
        "Hello World Wide Web",
        "Your Order ji",
        "Hello Pune team, status please",
        "Hi Delhi office, status please",
    ],
)
def test_business_words_after_a_cue_are_not_names(text: str) -> None:
    result = redact(text)
    assert result.text == text
    assert result.total == 0


@pytest.mark.parametrize(
    "word",
    [
        "Please",
        "Kindly",
        "Order",
        "Refund",
        "Invoice",
        "Payment",
        "Delivery",
        "Complaint",
        "Request",
        "Ticket",
        "World",
        "Web",
    ],
)
def test_each_business_stop_word_after_a_greeting_is_left_alone(word: str) -> None:
    text = f"Hello {word} update is ready"
    assert redact(text).text == text
    lower = f"hello {word.lower()} update is ready"
    assert redact(lower).text == lower


@pytest.mark.parametrize(
    ("text", "expected"),
    [("Thanks, Rahul", "Thanks, [NAME]"), ("Hello Asha", "Hello [NAME]")],
)
def test_real_names_after_the_same_cues_are_still_masked(text: str, expected: str) -> None:
    result = redact(text)
    assert result.text == expected
    assert result.counts.get("name") == 1


# F9. a start cue needs a second address token


@pytest.mark.parametrize(
    "text",
    ["Room 5 is free", "Shop 24 offer", "Please address: the issue", "Flat 3 is sold out"],
)
def test_a_start_cue_with_one_number_alone_is_not_an_address(text: str) -> None:
    result = redact(text)
    assert result.text == text
    assert result.total == 0


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Flat 4B, Green Heights, Pune 411001", "[ADDRESS]"),
        ("House 12 MG Road", "[ADDRESS]"),
    ],
)
def test_a_start_cue_with_a_second_address_token_is_still_an_address(
    text: str, expected: str
) -> None:
    result = redact(text)
    assert result.text == expected
    assert result.counts.get("address") == 1


# F10. known_names: minimum length and already masked tokens


def test_known_names_shorter_than_three_characters_are_ignored() -> None:
    text = "Al wrote to Bo about it"
    result = redact(text, known_names=["Al", "Bo", "A"])
    assert result.text == text
    assert result.counts.get("name", 0) == 0


def test_a_known_name_of_exactly_three_characters_is_masked() -> None:
    result = redact("Raj wrote in", known_names=["Raj"])
    assert result.text == "[NAME] wrote in"
    assert result.counts.get("name") == 1


def test_a_known_name_is_stripped_before_the_length_check() -> None:
    text = "Al wrote"
    assert redact(text, known_names=["  Al  "]).text == text


def test_a_known_name_inside_a_masked_email_domain_is_skipped() -> None:
    result = redact("a@b.test", known_names=["test"])
    assert result.text == "a***@b***.test"
    assert nonzero(result) == {"email": 1}


def test_a_known_name_is_still_masked_outside_the_masked_token() -> None:
    result = redact("a@b.test and the test result", known_names=["test"])
    assert result.text == "a***@b***.test and the [NAME] result"
    assert nonzero(result) == {"email": 1, "name": 1}


# F11. known_names is literal, parts must be passed for lone mentions


def test_a_full_known_name_does_not_mask_a_lone_first_name_today() -> None:
    result = redact("Rahul Sharma wrote; Rahul replied", known_names=["Rahul Sharma"])
    assert result.text == "[NAME] wrote; Rahul replied"
    assert result.counts.get("name") == 1


def test_passing_the_parts_as_well_masks_lone_mentions() -> None:
    names = ["Rahul Sharma", "Rahul", "Sharma"]
    result = redact("Rahul Sharma wrote; Rahul replied; Mr Sharma agreed", known_names=names)
    assert result.text == "[NAME] wrote; [NAME] replied; Mr [NAME] agreed"
    assert result.counts.get("name") == 3


# F12. hostile input for the new rules: 50,000 characters in under one second


@pytest.mark.parametrize(
    "text",
    [
        "hi " + "aa " * (LONG // 3),
        "hi rahul " * (LONG // 9),
        "dear " + "a" * LONG,
        "my name is " + "ab " * (LONG // 3),
        "Hello " + "Aa " * (LONG // 3),
        "Hello " + "Aa-" * (LONG // 3),
        "Hello " + "Aa-Bb " * (LONG // 6),
        "Dear " + "D'Aa " * (LONG // 5),
        "Dear " + "'" * LONG,
        "Dear " + "-" * LONG,
        "Dear " + "Aa'" * (LONG // 3),
        "Regards," + "\n" * LONG,
        "Regards," + "\n\n\n\n" * (LONG // 4),
        "Regards,\n\n\n" * (LONG // 12),
        "Regards,\n\n\nXx\n" * (LONG // 15),
        "Regards, \n \n \n" * (LONG // 14),
        "Thanks,\n\n" + "rahul " * (LONG // 6),
    ],
    ids=[
        "lower-hi-words",
        "lower-hi-repeated",
        "dear-one-long-lower-word",
        "my-name-is-lower",
        "four-word-cap-names",
        "hyphen-chain",
        "hyphen-pairs",
        "apostrophe-pairs",
        "apostrophes-only",
        "hyphens-only",
        "apostrophe-chain",
        "regards-then-newlines",
        "regards-blank-runs",
        "regards-repeated-blank-runs",
        "regards-blank-then-name-repeated",
        "regards-whitespace-lines",
        "thanks-lower-names",
    ],
)
def test_hostile_input_for_the_new_name_rules_does_not_hang(text: str) -> None:
    _timed(text)


@pytest.mark.parametrize(
    "text",
    [
        "Flat 1,\n" * (LONG // 8),
        "Flat 1,\n\n" * (LONG // 9),
        "Address:\n" * (LONG // 9),
        "Address:" + "\n" * LONG,
        "Address: a\n" * (LONG // 11),
        "Address: " + "a,\n" * (LONG // 3),
        "Flat 4B, Green Heights,\n" * (LONG // 24),
        "Flat 1, Lake Road\nPune\n" * (LONG // 23),
        "House 1 Road\n" + "Pune 411001\n" * (LONG // 12),
        "pin " + "560 " * (LONG // 4),
        "PIN: " + "56 0 " * (LONG // 5),
        "pin " + "560-" * (LONG // 4),
        "pin 560 001 " * (LONG // 12),
        "Room 5 " * (LONG // 7),
        "Shop 24 offer\n" * (LONG // 14),
        "Address:\n \n \n" * (LONG // 14),
    ],
    ids=[
        "flat-comma-newlines",
        "flat-comma-blank-lines",
        "label-newline-repeated",
        "label-then-newlines",
        "label-short-lines",
        "label-comma-newline-chain",
        "multi-line-addresses",
        "short-city-lines",
        "pin-lines",
        "pin-spaced-chain",
        "pin-short-groups",
        "pin-hyphen-chain",
        "pin-spaced-repeated",
        "room-repeated",
        "shop-offer-lines",
        "label-whitespace-lines",
    ],
)
def test_hostile_input_for_the_new_address_rules_does_not_hang(text: str) -> None:
    _timed(text)


def test_hostile_known_names_with_masked_tokens_does_not_hang() -> None:
    text = "a@b.test " * (LONG // 9)
    _timed(text, known_names=["test", "Raj", "b", "Rahul Sharma"])


# ================================================================================================
# RED-AUDIT PR b, reviewer findings round 2 (tests written from the findings, before the fix)
#
#   R1  a capitalised stop word after real name words ends the name: the words before it are
#       masked, masking stops at the stop word. A team/role stop word cancels the whole match.
#       If the first word after the cue is a stop word nothing is masked.
#   R2  greetings and small talk after a cue are not names ('hi good morning', 'hey whats up').
#   R3  after a sign-off, a sentence starter (the, this, i, we, my, our, tomorrow) is not a name.
# ================================================================================================


def _r2(text: str) -> str:
    return redact(text).text


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Hello Asha Please check my order", "Hello [NAME] Please check my order"),
        ("Hi Rahul Thanks for the update", "Hi [NAME] Thanks for the update"),
        ("Hello Priya Kindly refund", "Hello [NAME] Kindly refund"),
        ("Hi Rahul Sharma Order 123 is late", "Hi [NAME] Order 123 is late"),
        ("Hello Asha Mehta Please", "Hello [NAME] Please"),
    ],
)
def test_a_capitalised_stop_word_ends_the_name_and_the_words_before_it_are_masked(
    text: str, expected: str
) -> None:
    assert _r2(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "Dear Zyrox Support Desk",
        "Best regards,\nZyrox Support Desk",
        "Hello Customer Care",
        "Dear Valued Customer",
        "Hi Billing Team",
    ],
)
def test_a_team_or_role_word_still_cancels_the_whole_match(text: str) -> None:
    assert _r2(text) == text


@pytest.mark.parametrize("text", ["Hello Please check", "Hi Order 5"])
def test_a_stop_word_straight_after_the_cue_masks_nothing(text: str) -> None:
    assert _r2(text) == text


@pytest.mark.parametrize(
    "text",
    [
        "hi good morning, my order is late",
        "hello good afternoon",
        "hi hope you are well",
        "hello bro where is my order",
        "hey whats up",
        "hi urgent help",
        "hello its been 5 days",
        "Hello Good Morning",
    ],
)
def test_greetings_and_small_talk_after_a_cue_are_not_names(text: str) -> None:
    assert _r2(text) == text


def test_a_real_lower_case_name_before_a_greeting_is_still_masked() -> None:
    assert _r2("hi rahul, good morning") == "hi [NAME], good morning"


@pytest.mark.parametrize(
    "text",
    [
        "Thanks,\n\nThe order is delayed",
        "Thanks,\nWe will wait",
        "Thanks,\nThis is urgent",
        "Thanks,\nI will wait",
        "Thanks,\n\nMy order is late",
        "Thanks,\nOur team will wait",
        "Thanks,\nTomorrow is fine",
    ],
)
def test_after_a_sign_off_a_sentence_starter_is_not_a_name(text: str) -> None:
    assert _r2(text) == text


def test_after_a_sign_off_a_real_name_is_still_masked() -> None:
    assert _r2("Thanks,\n\nRahul Sharma") == "Thanks,\n\n[NAME]"


@pytest.mark.parametrize(
    "text",
    [
        "Hello Asha Please " * (LONG // 18),
        "Hi Rahul Sharma Order " * (LONG // 22),
        "Hello Asha Mehta Kindly Please Thanks " * (LONG // 38),
        "Hello Asha Please\n" * (LONG // 18),
        "Thanks,\n\nThe " * (LONG // 13),
        "hi good morning " * (LONG // 16),
    ],
    ids=[
        "cue-name-stop-chain",
        "two-names-stop-chain",
        "name-then-many-stops",
        "stop-chain-newlines",
        "signoff-starter-chain",
        "greeting-chain",
    ],
)
def test_hostile_input_for_the_round_2_rules_does_not_hang(text: str) -> None:
    _timed(text)
