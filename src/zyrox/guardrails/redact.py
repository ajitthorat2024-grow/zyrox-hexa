"""One redaction engine for personal data before text reaches a model (ADR-0024).

``redact`` returns the masked text and how many items of each class were hidden (counts only,
never the values). Formats: email ``a***@b***.test``; phone, account and any other digit run of 9
or more keep the last 2 digits; card-length runs keep the last 4; Aadhaar, PAN, UPI and IFSC are
replaced whole by ``[AADHAAR]``, ``[PAN]``, ``[UPI]``, ``[IFSC]``. Order numbers under 9 digits,
amounts, dates and times are left alone. Names and addresses are heuristics (no NER): a name after
a cue word or in ``known_names`` becomes ``[NAME]``; an address after a label or a start cue
(flat, house, plot ...) and a PIN code after "pin" become ``[ADDRESS]``. The cue word stays.
Masked output is never masked again.
"""

import re
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

from zyrox.guardrails import pii_names as names
from zyrox.guardrails import pii_patterns as p

PiiClass = Literal[
    "email", "phone", "card", "aadhaar", "pan", "upi", "ifsc", "account", "name", "address"
]


@dataclass(frozen=True)
class Redaction:
    text: str
    counts: Mapping[str, int]  # PiiClass names that were found; numbers only

    @property
    def total(self) -> int:
        return sum(self.counts.values())


def _stars(digits: str, keep: int) -> str:
    return p.MASK * max(len(digits) - keep, 1) + digits[-keep:]


def redact(text: str, *, known_names: Sequence[str] = ()) -> Redaction:
    """Hide personal data. ``known_names`` (sender, matched customer) are hidden anywhere."""
    found: Counter[PiiClass] = Counter()

    def email_or_upi(m: re.Match[str]) -> str:
        if not m[3]:
            found["upi"] += 1
            return "[UPI]"
        found["email"] += 1
        return f"{m[1]}{p.MASK * 3}@{m[2]}{p.MASK * 3}{m[3]}"

    def aadhaar(m: re.Match[str]) -> str:
        found["aadhaar"] += 1
        return m["cue"] + m["gap"] + "[AADHAAR]"

    def account(m: re.Match[str]) -> str:
        found["account"] += 1
        return m["cue"] + _stars(re.sub(r"\D", "", m["num"]), 2)

    def run(m: re.Match[str]) -> str:
        if m["date"] is not None:
            return m[0]
        digits = re.sub(r"\D", "", m[0])
        # A leading 00 (0091 ...) is a country prefix; no card number starts with 0.
        is_card = p.CARD_MIN_DIGITS <= len(digits) <= p.CARD_MAX_DIGITS
        if is_card and not digits.startswith("00"):
            found["card"] += 1
            return _stars(digits, 4)
        found["phone"] += 1
        return _stars(digits, 2)

    out = p.EMAIL_OR_UPI.sub(email_or_upi, text)
    out = p.PAN.sub(lambda _: _count(found, "pan", "[PAN]"), out)
    out = p.IFSC.sub(lambda _: _count(found, "ifsc", "[IFSC]"), out)
    out = p.AADHAAR.sub(aadhaar, out)
    out = p.ACCOUNT.sub(account, out)
    out = p.NUMBER_RUN.sub(run, out)
    # Addresses first (a PIN inside one belongs to it), then names. Tokens are never re-masked.
    out, n = names.mask_addresses(out)
    out = _tally(found, "address", out, n)
    out, n = names.mask_pins(out)
    out = _tally(found, "address", out, n)
    out, n = names.mask_known_names(out, known_names)
    out = _tally(found, "name", out, n)
    out, n = names.mask_cue_names(out)
    out = _tally(found, "name", out, n)
    return Redaction(text=out, counts={k: v for k, v in found.items()})


def _count(found: "Counter[PiiClass]", cls: PiiClass, value: str) -> str:
    found[cls] += 1
    return value


def _tally(found: "Counter[PiiClass]", cls: PiiClass, text: str, n: int) -> str:
    if n:
        found[cls] += n
    return text


def mask_pii(text: str) -> str:
    """The masked text only (the name callers already use)."""
    return redact(text).text
