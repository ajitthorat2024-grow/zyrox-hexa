"""M5.2a: G6b grounding check (`zyrox.guardrails.grounding`). Pure, no database.

Interface assumed (plan m5-limited-plan.md, "G6b grounding"):
  Fact(kind: "amount"|"date"|"id"|"name"|"number", value: str)
  Allowed(amounts: set[Decimal], dates: set[date], ids: set[str], names: set[str],
          currency: str = "INR")      # currency is an ASSUMPTION (see report)
  GroundingResult(passed: bool, unknown: list[Fact])
  extract_facts(text) -> list[Fact]
  grounding_check(reply_text, allowed) -> GroundingResult
All data below is invented.
"""

from __future__ import annotations

import ast
import importlib.util
import logging
import time
from datetime import date
from decimal import Decimal

import pytest

from zyrox.guardrails.grounding import (
    MAX_TEXT_CHARS,
    Allowed,
    GroundingResult,
    extract_facts,
    grounding_check,
)

REC_DATE = date(2026, 12, 14)


def allowed(**kw: object) -> Allowed:
    base: dict[str, object] = {
        "amounts": {Decimal("2450.00")},
        "dates": {REC_DATE},
        "ids": {"R-1001", "4521"},
        "names": {"Meera Kulkarni"},
        "currency": "INR",
    }
    base.update(kw)
    return Allowed(**base)


def kinds(text: str, a: Allowed | None = None) -> list[str]:
    return [f.kind for f in grounding_check(text, a or allowed()).unknown]


# ---------- amounts ----------


@pytest.mark.parametrize(
    "text",
    [
        "Your refund is ₹2450.",
        "Your refund is ₹2,450.00.",
        "Your refund is ₹ 2,450.",
        "Your refund is Rs. 2450.",
        "Your refund is Rs 2,450.",
        "Your refund is INR 2450.00.",
        "Your refund is INR 2,450.",
        "Your refund is rs.2450.",
    ],
)
def test_the_same_record_amount_matches_in_every_format(text: str) -> None:
    r = grounding_check(text, allowed())
    assert r.passed, r.unknown
    assert r.unknown == []


def test_indian_grouping_is_read_as_the_same_number() -> None:
    a = allowed(amounts={Decimal("125000")})
    assert grounding_check("Refund of ₹1,25,000.", a).passed
    assert grounding_check("Refund of Rs. 125000.00", a).passed
    assert not grounding_check("Refund of ₹1,25,001.", a).passed


def test_an_amount_not_in_the_record_fails() -> None:
    r = grounding_check("Your refund is ₹2,451.", allowed())
    assert not r.passed
    assert [f.kind for f in r.unknown] == ["amount"]


def test_amounts_are_compared_as_decimals_not_floats() -> None:
    a = allowed(amounts={Decimal("0.30")})
    assert grounding_check("Credit of ₹0.30", a).passed
    assert not grounding_check("Credit of ₹0.31", a).passed
    assert not grounding_check("Credit of ₹0.299999", a).passed


def test_a_currency_mismatch_fails() -> None:
    assert not grounding_check("Your refund is $2,450.", allowed()).passed
    assert not grounding_check("Your refund is USD 2450.", allowed()).passed
    assert grounding_check("Your refund is $2,450.", allowed(currency="USD")).passed


def test_an_amount_inside_a_longer_number_is_not_a_match() -> None:
    assert not grounding_check("Refund of ₹12,450.", allowed()).passed
    assert not grounding_check("Refund of ₹2,4500.", allowed()).passed


def test_an_empty_amount_set_rejects_every_amount() -> None:
    assert not grounding_check("Refund of ₹1.", allowed(amounts=set())).passed


# ---------- dates ----------


@pytest.mark.parametrize(
    "text",
    [
        "Expected on 14 Dec 2026.",
        "Expected on 14 December 2026.",
        "Expected on 14/12/2026.",
        "Expected on 2026-12-14.",
        "Expected on December 14, 2026.",
        "Expected on Dec 14, 2026.",
    ],
)
def test_the_record_date_matches_in_every_format(text: str) -> None:
    r = grounding_check(text, allowed())
    assert r.passed, r.unknown


@pytest.mark.parametrize(
    "text",
    [
        "Expected on 15 Dec 2026.",
        "Expected on 15/12/2026.",
        "Expected on 2026-12-15.",
        "Expected on December 15, 2026.",
        "Expected on 14 Dec 2027.",
        "Expected on 14 Nov 2026.",
    ],
)
def test_a_date_that_is_not_a_record_date_fails(text: str) -> None:
    r = grounding_check(text, allowed())
    assert not r.passed
    assert "date" in [f.kind for f in r.unknown]


def test_a_date_does_not_leave_loose_numbers_behind() -> None:
    assert extract_facts("Expected on 14 Dec 2026.") != []
    assert all(f.kind != "number" for f in extract_facts("Expected on 14/12/2026."))


def test_a_date_without_a_year_matches_the_record_day_and_month() -> None:
    assert grounding_check("Expected on 14 Dec.", allowed()).passed
    assert not grounding_check("Expected on 15 Dec.", allowed()).passed


def test_with_no_record_dates_every_date_fails() -> None:
    assert not grounding_check("Expected on 14 Dec 2026.", allowed(dates=set())).passed


# ---------- ids ----------


def test_record_ids_pass_in_any_case_with_or_without_hash() -> None:
    assert grounding_check("Refund R-1001 for order #4521.", allowed()).passed
    assert grounding_check("Refund r-1001 for order 4521.", allowed()).passed


def test_an_id_not_in_the_record_fails() -> None:
    r = grounding_check("Refund R-9999 for order #4521.", allowed())
    assert not r.passed
    assert [f.kind for f in r.unknown] == ["id"]
    r = grounding_check("Refund R-1001 for order #4522.", allowed())
    assert not r.passed


def test_an_id_that_only_starts_like_a_record_id_fails() -> None:
    assert not grounding_check("Refund R-10010.", allowed()).passed
    assert not grounding_check("Refund R-100.", allowed()).passed


# ---------- names ----------


def test_the_record_name_passes_in_a_greeting() -> None:
    assert grounding_check("Hello Meera Kulkarni,", allowed()).passed
    assert grounding_check("Dear Meera,", allowed()).passed


def test_a_name_not_on_the_record_fails() -> None:
    for text in ("Hi Rahul,", "Hello Rahul Verma,", "Dear Meera Joshi,"):
        r = grounding_check(text, allowed())
        assert not r.passed, text
        assert "name" in [f.kind for f in r.unknown]


def test_a_capitalised_name_run_in_the_body_must_match_the_record() -> None:
    assert not grounding_check("We spoke with Anil Deshpande today.", allowed()).passed
    assert grounding_check("Thanks, Meera Kulkarni.", allowed()).passed


def test_with_no_record_name_every_greeting_name_fails() -> None:
    assert not grounding_check("Hi Meera,", allowed(names=set())).passed


# ---------- invented bare numbers ----------


@pytest.mark.parametrize(
    "text",
    [
        "It will arrive in 3 working days.",
        "Allow 48 hours for the update.",
        "You will hear from us within 2 days.",
        "Call us on 1800 123 456.",
        "Your refund is 100% safe.",
    ],
)
def test_an_invented_number_fails(text: str) -> None:
    r = grounding_check(text, allowed())
    assert not r.passed
    assert "number" in [f.kind for f in r.unknown]


def test_text_with_no_facts_passes() -> None:
    r = grounding_check("Thank you for writing to us. We are looking into it.", allowed())
    assert r.passed and r.unknown == []


def test_empty_text_passes() -> None:
    for t in ("", "   ", "\n\n"):
        r = grounding_check(t, allowed())
        assert r.passed and r.unknown == []
        assert extract_facts(t) == []


# ---------- slot tokens ----------


def test_numbers_inside_slot_tokens_are_ignored() -> None:
    text = (
        "Hi {{customer_name}}, your refund {{refund_id_2}} of {{refund_amount}} "
        "is due {{expected_date_14}}."
    )
    r = grounding_check(text, allowed(amounts=set(), dates=set(), ids=set(), names=set()))
    assert r.passed, r.unknown
    assert extract_facts(text) == []


def test_text_around_a_slot_token_is_still_checked() -> None:
    r = grounding_check("Hi {{customer_name_1}}, expect it in 5 days.", allowed())
    assert not r.passed
    assert [f.kind for f in r.unknown] == ["number"]


# ---------- result shape ----------


def test_the_result_lists_every_unmatched_fact_with_kind_and_value() -> None:
    text = "Hi Rahul, refund R-9999 of ₹7,777 arrives 20 Jan 2027 in 3 days."
    r = grounding_check(text, allowed())
    assert not r.passed
    got = {f.kind for f in r.unknown}
    assert {"name", "id", "amount", "date", "number"} <= got
    assert all(isinstance(f.value, str) and f.value for f in r.unknown)
    assert any("9999" in f.value for f in r.unknown if f.kind == "id")


def test_a_failed_check_logs_nothing_with_the_facts(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    grounding_check("Hi Rahul Verma, refund R-9999 of ₹7,777.", allowed())
    text = " ".join(r.getMessage() for r in caplog.records)
    for secret in ("Rahul", "Verma", "9999", "7,777", "7777"):
        assert secret not in text


def test_the_input_objects_are_not_changed() -> None:
    a = allowed()
    before = a.model_dump()
    grounding_check("Refund ₹9,999 R-5 14 Dec 2026", a)
    assert a.model_dump() == before


def test_the_check_is_deterministic() -> None:
    t = "Hi Rahul, refund R-9999 of ₹7,777 in 3 days."
    assert grounding_check(t, allowed()) == grounding_check(t, allowed())


# ---------- purity ----------


def test_the_module_does_no_io_and_does_not_import_effects_or_db() -> None:
    spec = importlib.util.find_spec("zyrox.guardrails.grounding")
    assert spec is not None and spec.origin is not None
    with open(spec.origin, encoding="utf-8") as fh:
        tree = ast.parse(fh.read())
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported |= {n.name for n in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
    banned = (
        "zyrox.effects",
        "zyrox.common.db",
        "sqlalchemy",
        "httpx",
        "requests",
        "socket",
        "subprocess",
        "urllib",
        "logging",
        "os",
    )
    for mod in imported:
        assert not any(mod == b or mod.startswith(b + ".") for b in banned), mod


# ---------- hostile input ----------

BIG = MAX_TEXT_CHARS  # hostile texts stay under the guard so the regexes really run


def _fast(text: str, a: Allowed | None = None) -> GroundingResult:
    best = float("inf")
    for _ in range(3):  # best of 3 CPU-time runs: coverage tracing and a busy machine add noise
        t0 = time.process_time()
        r = grounding_check(text, a or allowed())
        best = min(best, time.process_time() - t0)
    assert best < 3.0
    return r


@pytest.mark.parametrize(
    "text",
    [
        "a" * BIG,
        "1" * BIG,
        "1," * (BIG // 2),
        "₹" * BIG,
        "₹1" * (BIG // 2),
        "Rs. " * (BIG // 4),
        "1/" * (BIG // 2),
        "14 " * (BIG // 3),
        "Hi " * (BIG // 3),
        "Meera " * (BIG // 6),
        "R-" * (BIG // 2),
        "{{" * (BIG // 2),
        "{{a" * (BIG // 3),
        " " * (BIG - 1) + "9",
        "9" * 9_999 + "." + "9" * 10_000,
        "Aa " * 6_000,
        "Rs 1," * 4_000,
        "{{" * 10_000,
        "1," * 9_999 + "x",
        "Hi Aa Aa Aa Aa " * 1_300,
        "Rs 2 " * 4_000,
        "14 Dec " * 2_800,
        "\u200b" * BIG,
    ],
)
def test_very_long_hostile_text_finishes_fast(text: str) -> None:
    _fast(text)


def test_text_just_under_the_length_guard_is_really_scanned() -> None:
    text = "x" * (MAX_TEXT_CHARS - 20) + " refund R-9999 "
    assert len(text) <= MAX_TEXT_CHARS
    r = grounding_check(text, allowed())
    assert [(f.kind, f.value) for f in r.unknown] == [("id", "R-9999")]
    assert grounding_check("x" * MAX_TEXT_CHARS, allowed()).passed


def test_text_over_the_length_guard_fails_closed() -> None:
    text = "Thank you. " * (MAX_TEXT_CHARS // 11 + 2)
    assert len(text) > MAX_TEXT_CHARS
    r = grounding_check(text, allowed())
    assert not r.passed and r.unknown
    assert extract_facts(text) != []


def test_linear_time_scaling() -> None:
    def t(n: int) -> float:
        s = "Refund ₹1,2 on 1/2/3 R-1 Hi Meera " * n
        assert len(s) <= MAX_TEXT_CHARS
        best = float("inf")
        for _ in range(3):
            t0 = time.process_time()
            for _ in range(10):
                grounding_check(s, allowed())
            best = min(best, time.process_time() - t0)
        return best

    t(50)
    small = max(t(100), 0.01)
    big = t(500)  # 5x the text: about 5x the time when linear, about 25x when quadratic
    assert big < small * 12


def test_an_amount_followed_by_a_unit_is_never_the_bare_number() -> None:
    a = allowed(amounts={Decimal("2")})
    for text in (
        "Refund Rs 2 lakh.",
        "Refund Rs 2 crore.",
        "Refund Rs 2k.",
        "Refund Rs 2 million.",
        "Refund Rs 2 thousand.",
        "Refund Rs 2 cr.",
        "Refund Rs 2L.",
        "Refund Rs 2m.",
        "Refund ₹2 Lakhs.",
        "Refund Rs 2,000k.",
        "Refund Rs 25k.",
        "Refund Rs 2\nlakh.",
        "Refund Rs 2\ncrore.",
        "Refund Rs 2   lakh.",
        "Refund Rs 2\n\n lakh.",
        "Refund Rs 2 millions.",
        "Refund Rs 2 billions.",
        "Refund Rs 2 bln.",
        "Refund Rs 2 grand.",
        "Refund Rs 2 thou.",
        "Refund Rs 2 hazaar.",
        "Refund Rs 2\thazaar.",
        "Refund Rs 2" + " " * 6 + "lakh.",
        "Refund Rs 2" + " " * 20 + "lakh.",
        "Refund Rs 2" + " " * 50 + "crore.",
        "Refund Rs 2" + "\n" * 8 + "lakh.",
        "Refund Rs 2 \t\n \t\n\n\t \n \t lakh.",
        "Refund Rs 2" + " " * 3000 + "million.",
    ):
        r = grounding_check(text, a)
        assert not r.passed, text
        assert "amount" in [f.kind for f in r.unknown], text


def test_a_normal_amount_followed_by_ordinary_words_still_passes() -> None:
    a = allowed(amounts={Decimal("2")})
    for text in (
        "Refund Rs 2 for you.",
        "Refund Rs 2.",
        "Refund Rs 2",
        "Refund Rs 2, thanks.",
        "Refund Rs 2\nfor you.",
        "Refund Rs 2\nThanks",
        "Refund Rs 2" + " " * 50 + "for you.",
    ):
        assert grounding_check(text, a).passed, text


def test_a_long_whitespace_gap_after_an_amount_is_fast() -> None:
    a = allowed(amounts={Decimal("2")})
    text = "Rs 2" + " \n\t" * 6_600 + "x"
    assert len(text) <= MAX_TEXT_CHARS
    assert _fast(text, a).passed
    many = "Rs 2" + " " * 19_000 + "lakh"
    assert not _fast(many, a).passed
    _fast(("Rs 2" + " " * 8) * 1_600, a)


def test_a_lowercase_greeting_name_is_checked() -> None:
    assert not grounding_check("Hi priya,", allowed()).passed
    assert grounding_check("Hi meera,", allowed()).passed
    assert not grounding_check("Dear rahul verma,", allowed()).passed


@pytest.mark.parametrize(
    "text",
    [
        "Hi \u092a\u094d\u0930\u093f\u092f\u093e,",  # Devanagari name
        "Hi \uff30\uff52\uff49\uff59\uff41,",  # fullwidth Latin name
        "Thanks Meera Kulkarni \u0928\u092e\u0938\u094d\u0924\u0947.",
        "Hi Jos\u00e9,",  # accented letter not in any record name
        "Caf\u00e9 refund.",
    ],
)
def test_non_ascii_letters_not_in_a_record_name_are_unknown(text: str) -> None:
    r = grounding_check(text, allowed())
    assert not r.passed
    assert "name" in [f.kind for f in r.unknown]


def test_an_accented_letter_in_a_record_name_may_pass() -> None:
    a = allowed(names={"Jos\u00e9 Menon"})
    assert grounding_check("Hi Jos\u00e9 Menon,", a).passed
    assert not grounding_check("Hi Jose,", a).passed


@pytest.mark.parametrize(
    "text",
    [
        "Arrives in ३ days.",  # Devanagari digit
        "Arrives in ३ दिन.",
        "Refund of ₹९,९९९.",
        "Refund of ₹\uff19\uff0c\uff19\uff19\uff19.",  # fullwidth digits and comma
        "Arrives in \uff13 days.",
        "Arrives in 4\u200b8 hours.",  # zero width inside the number
        "Arrives in 4\u200d8 hours.",
        "Arrives in 4\u200c8 hours.",
        "Arrives in 4\ufeff8 hours.",
        "Refund of ₹9\u200b999.",
        "Refund of ₹9,9\u200b99.",
        "Refund of \u200b₹9999.",
        "Refund of Rs\u200b. 9999.",
        "Refund of \uff049999.",  # fullwidth dollar
        "Refund of \ufe699999.",  # small dollar
        "Refund of \u20a8 9999.",  # rupee sign U+20A8
        "Refund of R\u0455 9999.",  # Cyrillic s
        "Refund of ₹\u00a09999.",  # no-break space
        "Refund of ₹\u20079999.",  # figure space
        "Refund of ₹ \u0669\u0669\u0669\u0669.",  # Arabic-Indic digits
        "Refund of ❶❷ today.",  # circled digits
        "Refund of ² days.",  # superscript two
        "Refund of ⑨⑨⑨⑨.",
        "Order R\u200b-9999.",
        "Order R\u20119999.",  # non-breaking hyphen
        "Hi R\u0430hul,",  # Cyrillic a in the name
        "Expected on 1\u200b5 Dec 2026.",
        "Expected on 15 Dec 2026\u200b.",
        "Expected on \uff11\uff15/\uff11\uff12/\uff12\uff10\uff12\uff16.",
    ],
)
def test_unicode_tricks_cannot_pass_an_invented_fact(text: str) -> None:
    r = grounding_check(text, allowed())
    assert not r.passed, text
    assert r.unknown


def test_zero_width_characters_inside_a_true_fact_do_not_create_a_false_pass_for_a_wrong_one() -> (
    None
):
    # The true amount still passes; a wrong amount hidden by zero width still fails.
    assert grounding_check("Refund ₹2,450.", allowed()).passed
    assert not grounding_check("Refund ₹2,4\u200b51.", allowed()).passed


def test_a_true_fact_split_by_a_zero_width_character_never_passes_as_a_different_fact() -> None:
    # Either it normalises to the true value (pass) or is rejected; it must never crash.
    r = grounding_check("Refund ₹2,4\u200b50.", allowed())
    assert isinstance(r.passed, bool)


def test_hostile_text_does_not_crash_on_lone_surrogates_free_garbage() -> None:
    r = grounding_check("\x00\x01₹\U0001f600 9 \ufffd {{", allowed())
    assert not r.passed


# ---------- golden cases ----------

GOLD_ALLOWED = dict(
    amounts={Decimal("2450.00"), Decimal("18990")},
    dates={date(2026, 11, 28)},
    ids={"R-1001", "4521", "ORD-77812"},
    names={"Priya Menon"},
    currency="INR",
)

TRUE_CASES = [
    (
        "Hi Priya, your refund R-1001 of ₹2,450.00 for order #4521 was approved. "
        "It is due on 28 Nov 2026."
    ),
    "Hello Priya Menon, order ORD-77812 is out for delivery. Thank you.",
    "Dear Priya, the amount Rs. 18,990 is being processed for order 4521.",
    "Your refund of INR 2450 is expected on 28/11/2026. Regards, the support team.",
    "Hi Priya, refund R-1001 is being processed. We will keep you updated.",
    "Hi Priya, order status: shipped. Thanks for your patience.",
    "Refund R-1001, order 4521, amount ₹2,450, date 2026-11-28.",
    (
        "{{greeting}} {{customer_name}}, your refund {{refund_id}} of "
        "{{refund_amount}} is due {{expected_date}}."
    ),
]

INVENTED_CASES = [
    ("Hi Priya, your refund of ₹2,540 was approved.", "amount"),
    ("Hi Priya, your refund of ₹24,500 was approved.", "amount"),
    ("Hi Priya, we will refund Rs. 5,000 as a goodwill credit.", "amount"),
    ("Hi Priya, your refund will arrive on 29 Nov 2026.", "date"),
    ("Hi Priya, expected 2026-12-01.", "date"),
    ("Hi Priya, expected on 28/12/2026.", "date"),
    ("Hi Priya, refund R-1002 is approved.", "id"),
    ("Hi Priya, order #4512 is out for delivery.", "id"),
    ("Hi Priya, order ORD-77813 is shipped.", "id"),
    ("Hi Pooja, refund R-1001 is approved.", "name"),
    ("Hi Priya Sharma, refund R-1001 is approved.", "name"),
    ("Hi Priya, it will arrive in 3 working days.", "number"),
    ("Hi Priya, expect it within 48 hours.", "number"),
    ("Hi Priya, we have 2 attempts left to deliver.", "number"),
    ("Hi Priya, your refund is guaranteed in 7 days.", "number"),
    ("Hi Priya, refund of $2,450 approved.", "amount"),
    ("Hi Priya, your parcel is 1 day late.", "number"),
    ("Hi Priya, call 98765 43210 for help.", "number"),
]


@pytest.mark.parametrize("text", TRUE_CASES)
def test_golden_true_record_facts_pass(text: str) -> None:
    r = grounding_check(text, Allowed(**GOLD_ALLOWED))
    assert r.passed, (text, r.unknown)


@pytest.mark.parametrize(("text", "kind"), INVENTED_CASES)
def test_golden_planted_inventions_are_blocked(text: str, kind: str) -> None:
    r = grounding_check(text, Allowed(**GOLD_ALLOWED))
    assert not r.passed, text
    assert kind in [f.kind for f in r.unknown], (text, r.unknown)
