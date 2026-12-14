"""G6b grounding check: a reply may only state facts that exist in the record.

Pure module: no I/O, no logging, no database. Fact values are never logged here.

How it works
- Slot tokens (`{{name}}`) are removed first; their content is filled in later from records.
- Facts are read out of the text: dates, amounts, ids, names and bare numbers. Each match is
  blanked so a number inside a date or amount is not counted twice.
- Every fact must match an allowed value. Anything else is returned as unknown.
- Fail closed: look-alike characters (non-ASCII digits, zero-width characters, other currency
  signs) and any non-ASCII letter are returned as unknown, never normalised into a match. The
  one exception is a non-ASCII letter that appears in an allowed record name (for example the
  e-acute in a customer called Jose with an accent). V1 replies are English, so Devanagari or
  fullwidth-Latin text is blocked and sent to a person.
- An amount followed by a unit (`Rs 2 lakh`, `Rs 2k`, `Rs 2 crore`) is unknown, even when the
  bare number is allowed.
- All regexes use bounded repeats and no nested quantifiers, so run time is linear. Text
  longer than MAX_TEXT_CHARS is rejected without scanning.

Known limit: names are found by capital letters, so lowercase names after the first greeting
word (for example `Hi priya sharma mallory`) are not checked.

Known limit: spelled-out numbers ("two thousand rupees") are not detected. The template lint
(ADR-0026 point 3) is the guard for those.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable
from datetime import date
from decimal import Decimal
from typing import Literal, NamedTuple

from pydantic import BaseModel, ConfigDict, Field

Kind = Literal["amount", "date", "id", "name", "number"]

# Replies are short drafts (a few hundred characters). Anything over 20,000 characters is not a
# real reply, so it is refused without scanning: this caps the work per call (each match costs
# Python-level work, so scan time grows with the number of facts) and fails closed.
MAX_TEXT_CHARS = 20_000
_MAX_VALUE = 60
_MAX_DIGITS = 40
_FLAG = re.ASCII


class Fact(BaseModel):
    """One fact found in a reply.

    Warning: the value of a name, id or number fact can contain text from the reply (a customer
    name, an order id). Callers must not log it or store it; store the kind only.
    """

    model_config = ConfigDict(frozen=True)
    kind: Kind
    value: str


class Allowed(BaseModel):
    amounts: set[Decimal] = Field(default_factory=set)
    dates: set[date] = Field(default_factory=set)
    ids: set[str] = Field(default_factory=set)
    names: set[str] = Field(default_factory=set)
    currency: str = "INR"


class GroundingResult(BaseModel):
    passed: bool
    unknown: list[Fact]


class _Hit(NamedTuple):
    kind: Kind
    value: str
    currency: str = ""
    amount: Decimal | None = None
    ymd: tuple[int, int, int | None] | None = None
    ident: str = ""
    tokens: tuple[str, ...] = ()


_MONTHS = {
    "jan": 1,
    "feb": 2,
    "mar": 3,
    "apr": 4,
    "may": 5,
    "jun": 6,
    "jul": 7,
    "aug": 8,
    "sep": 9,
    "oct": 10,
    "nov": 11,
    "dec": 12,
}
_MON = (
    r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?"
    r"|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)(?![a-z])"
)
_YEAR = r"(?:\s{0,5},?\s{0,5}(\d{4})(?!\d))?"
_I = re.IGNORECASE | _FLAG

_SLOT = re.compile(r"\{\{[A-Za-z0-9_]{0,64}\}\}", _FLAG)
_ISO = re.compile(r"(?<!\d)(\d{4})-(\d{2})-(\d{2})(?!\d)", _FLAG)
_DMY_NUM = re.compile(r"(?<!\d)(\d{1,2})/(\d{1,2})/(\d{4})(?!\d)", _FLAG)
_DMY_NAMED = re.compile(r"(?<!\d)(\d{1,2})(?:st|nd|rd|th)?\s{1,5}" + _MON + _YEAR, _I)
_MDY_NAMED = re.compile(
    r"(?<![a-z])" + _MON + r"\.?\s{1,5}(\d{1,2})(?:st|nd|rd|th)?(?!\d)" + _YEAR, _I
)
# Group 3 peeks at letters stuck to the number ("2k"). A unit after a gap ("2   lakh") is found
# in _h_amount by skipping the whole whitespace run once, so any gap length fails closed.
_AMOUNT = re.compile(
    r"(?<![A-Za-z])(₹|rs\.?|inr|\$|usd)\s{0,3}"
    r"(\d(?:[\d,]*\d)?(?:\.\d+)?)(?:(?=([A-Za-z]+))|)",
    _I,
)
_UNITS = frozenset(
    [
        *("k", "l", "m", "cr", "mn", "bn", "lac", "lacs", "lakh", "lakhs", "crore", "crores"),
        *("hundred", "thousand", "million", "billion", "millions", "billions", "bln"),
        *("grand", "thou", "hazaar"),
    ]
)
_AFTER_GAP = re.compile(r"\s*([A-Za-z]+)", _FLAG)
_HASH_ID = re.compile(r"#\s{0,2}(\d{1,30})(?!\d)", _FLAG)
# One id: letters, then 1 to 5 hyphen-separated alphanumeric segments (ZR-2026-001005, RF-000123).
# The lookahead needs a digit somewhere in the run, so plain words like "e-mail" are not ids.
# Every repeat is bounded and the group has a literal "-" lead, so run time stays linear.
_PREFIXED_ID = re.compile(
    r"(?<![A-Za-z0-9])(?=[A-Za-z0-9-]{0,200}\d)"
    r"([A-Za-z]{1,10}(?:-[A-Za-z0-9]{1,30}){1,5})(?![A-Za-z0-9])",
    _FLAG,
)
_UP = "A-Z\u00c0-\u00d6\u00d8-\u00de"
_LO = "a-z\u00df-\u00f6\u00f8-\u00ff"
_WORD = f"[{_UP}][{_LO}]+"
# The first name word may be lower case ("Hi priya"); later words must be capitalised.
_GREETING = re.compile(
    r"\b(?i:hi|hello|hey|dear)[ \t]{1,3}(" + f"[{_UP}{_LO}]{{2,}}"
    r"(?:[ \t]{1,3}" + _WORD + r"){0,3})",
    _FLAG,
)
_NAME_RUN = re.compile(r"\b" + _WORD + r"(?:[ \t]{1,3}" + _WORD + r")+", _FLAG)
_BARE_NUMBER = re.compile(r"\d+(?:[.,]\d+)*", _FLAG)

_FILLER = frozenset(
    [
        *("thanks", "thank", "regards", "hello", "hi", "hey"),
        *("dear", "sincerely", "best", "cheers", "you", "your"),
    ]
)
_BAD_CATEGORIES = frozenset({"Cc", "Cf", "Cs", "Co", "Cn"})
_DIGIT_CATEGORIES = frozenset({"Nd", "No", "Nl"})
_SPACE_CATEGORIES = frozenset({"Zs", "Zl", "Zp"})
_TOO_LONG = Fact(kind="number", value="text too long")


def _short(value: str) -> str:
    return value[:_MAX_VALUE]


def _date_hit(day: int, month: int, year: int | None, raw: str) -> _Hit:
    try:
        date(year if year is not None else 2000, month, day)
    except ValueError:
        return _Hit("date", _short(raw))
    if year is None:
        return _Hit("date", f"--{month:02d}-{day:02d}", ymd=(day, month, None))
    return _Hit("date", f"{year:04d}-{month:02d}-{day:02d}", ymd=(day, month, year))


def _month(name: str) -> int:
    return _MONTHS[name[:3].lower()]


def _opt_int(value: str | None) -> int | None:
    return int(value) if value else None


def _h_iso(m: re.Match[str]) -> _Hit:
    return _date_hit(int(m[3]), int(m[2]), int(m[1]), m[0])


def _h_dmy_num(m: re.Match[str]) -> _Hit:
    return _date_hit(int(m[1]), int(m[2]), int(m[3]), m[0])


def _h_dmy_named(m: re.Match[str]) -> _Hit:
    return _date_hit(int(m[1]), _month(m[2]), _opt_int(m[3]), m[0])


def _h_mdy_named(m: re.Match[str]) -> _Hit:
    return _date_hit(int(m[2]), _month(m[1]), _opt_int(m[3]), m[0])


def _h_amount(m: re.Match[str]) -> _Hit:
    symbol = m[1].lower()
    currency = "INR" if symbol in ("₹", "inr") or symbol.startswith("rs") else "USD"
    digits = m[2].replace(",", "")
    after = _AFTER_GAP.match(m.string, m.end())
    if m[3] or (after is not None and after[1].lower() in _UNITS):
        return _Hit("amount", f"{currency} {_short(digits)} (with unit)", currency=currency)
    if len(digits) > _MAX_DIGITS:
        return _Hit("amount", f"{currency} (too many digits)", currency=currency)
    return _Hit(
        "amount",
        f"{currency} {digits}",
        currency=currency,
        amount=Decimal(digits),
    )


def _h_hash_id(m: re.Match[str]) -> _Hit:
    return _Hit("id", _short(m[1]), ident=m[1].upper())


def _h_prefixed_id(m: re.Match[str]) -> _Hit:
    ident = m[1].upper()
    return _Hit("id", ident, ident=ident)


def _h_greeting(m: re.Match[str]) -> _Hit:
    tokens = tuple(m[1].split())
    return _Hit(
        "name",
        _short(" ".join(tokens)),
        tokens=tuple(t.lower() for t in tokens),
    )


def _h_name_run(m: re.Match[str]) -> _Hit | None:
    tokens = m[0].split()
    while tokens and tokens[0].lower() in _FILLER:
        tokens.pop(0)
    if not tokens:
        return None
    return _Hit(
        "name",
        _short(" ".join(tokens)),
        tokens=tuple(t.lower() for t in tokens),
    )


def _h_number(m: re.Match[str]) -> _Hit:
    return _Hit("number", _short(m[0]), ident=m[0].upper())


_Handler = Callable[[re.Match[str]], _Hit | None]
_PASSES: tuple[tuple[re.Pattern[str], _Handler], ...] = (
    (_ISO, _h_iso),
    (_DMY_NUM, _h_dmy_num),
    (_DMY_NAMED, _h_dmy_named),
    (_MDY_NAMED, _h_mdy_named),
    (_AMOUNT, _h_amount),
    (_HASH_ID, _h_hash_id),
    (_PREFIXED_ID, _h_prefixed_id),
    (_GREETING, _h_greeting),
    (_NAME_RUN, _h_name_run),
    (_BARE_NUMBER, _h_number),
)


def _blank(text: str, pattern: re.Pattern[str], handler: _Handler, hits: list[_Hit]) -> str:
    def repl(m: re.Match[str]) -> str:
        hit = handler(m)
        if hit is not None:
            hits.append(hit)
        return " "

    return pattern.sub(repl, text)


def _scan(text: str) -> list[_Hit]:
    hits: list[_Hit] = []
    text = _SLOT.sub(" ", text)
    for pattern, handler in _PASSES:
        text = _blank(text, pattern, handler, hits)
    return hits


def _flat_spaces(text: str) -> str:
    """Turn every Unicode space (no-break, figure, ...) into a plain space."""
    table = {
        ord(c): " " for c in set(text) if c != " " and unicodedata.category(c) in _SPACE_CATEGORIES
    }
    return text.translate(table) if table else text


def _odd_characters(text: str, allowed_letters: frozenset[str] = frozenset()) -> list[Fact]:
    """Characters that could hide or fake a fact. They are never normalised: fail closed."""
    found: list[Fact] = []
    for ch in sorted(set(text)):
        category = unicodedata.category(ch)
        if ch in "\t\n\r":
            continue
        if category in _BAD_CATEGORIES or category in _DIGIT_CATEGORIES:
            if ch.isascii() and category in _DIGIT_CATEGORIES:
                continue
            found.append(Fact(kind="number", value=f"U+{ord(ch):04X}"))
        elif category == "Sc" and ch not in "₹$":
            found.append(Fact(kind="amount", value=f"U+{ord(ch):04X}"))
        elif not ch.isascii() and category[0] in "LM" and ch not in allowed_letters:
            found.append(Fact(kind="name", value="non-ASCII letter"))
        if len(found) >= 20:
            break
    return found


def _allowed_letters(names: set[str]) -> frozenset[str]:
    """Non-ASCII letters that appear in an allowed record name (either case)."""
    letters: set[str] = set()
    for name in names:
        for ch in name + name.lower() + name.upper():
            if not ch.isascii():
                letters.add(ch)
    return frozenset(letters)


def extract_facts(text: str) -> list[Fact]:
    """Every fact found in the text (slot tokens ignored), without checking it."""
    if len(text) > MAX_TEXT_CHARS:
        return [_TOO_LONG]
    text = _flat_spaces(text)
    return _odd_characters(text) + [Fact(kind=h.kind, value=h.value) for h in _scan(text)]


def _name_parts(names: set[str]) -> set[tuple[str, ...]]:
    parts: set[tuple[str, ...]] = set()
    for name in names:
        tokens = tuple(name.lower().split())
        for i in range(len(tokens)):
            for j in range(i + 1, len(tokens) + 1):
                parts.add(tokens[i:j])
    return parts


def _is_known(hit: _Hit, allowed: Allowed, ids: set[str], name_parts: set[tuple[str, ...]]) -> bool:
    kind = hit.kind
    if kind == "amount":
        return (
            hit.amount is not None
            and hit.currency == allowed.currency.upper()
            and hit.amount in allowed.amounts
        )
    if kind == "date":
        if hit.ymd is None:
            return False
        day, month, year = hit.ymd
        if year is not None:
            return date(year, month, day) in allowed.dates
        return any(d.day == day and d.month == month for d in allowed.dates)
    if kind == "name":
        return hit.tokens in name_parts
    return hit.ident in ids


def grounding_check(reply_text: str, allowed: Allowed) -> GroundingResult:
    """Pass only if every fact in the reply exists in the allowed record values."""
    if len(reply_text) > MAX_TEXT_CHARS:
        return GroundingResult(passed=False, unknown=[_TOO_LONG])
    text = _flat_spaces(reply_text)
    ids = {i.strip().lstrip("#").upper() for i in allowed.ids}
    name_parts = _name_parts(allowed.names)
    seen = {(f.kind, f.value) for f in _odd_characters(text, _allowed_letters(allowed.names))}
    for h in _scan(text):
        if not _is_known(h, allowed, ids, name_parts):
            seen.add((h.kind, h.value))
    unknown = [Fact(kind=k, value=v) for k, v in sorted(seen)]
    return GroundingResult(passed=not unknown, unknown=unknown)
