"""One redaction engine for personal data before text reaches a model (ADR-0024).

``redact`` returns the masked text and how many items of each class were hidden (counts only,
never the values). Formats: email ``a***@b***.test``; phone, account and any other digit run of 9
or more keep the last 2 digits; card-length runs keep the last 4; Aadhaar, PAN, UPI and IFSC are
replaced whole by ``[AADHAAR]``, ``[PAN]``, ``[UPI]``, ``[IFSC]``. Order numbers under 9 digits,
amounts, dates and times are left alone. Masked output is never masked again.
"""

import re
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

from zyrox.guardrails import pii_patterns as p

PiiClass = Literal[
    "email", "phone", "card", "aadhaar", "pan", "upi", "ifsc", "account", "name", "address"
]


@dataclass(frozen=True)
class Redaction:
    text: str
    counts: Mapping[PiiClass, int]  # classes that were found; numbers only

    @property
    def total(self) -> int:
        return sum(self.counts.values())


def _stars(digits: str, keep: int) -> str:
    return p.MASK * max(len(digits) - keep, 1) + digits[-keep:]


def redact(text: str, *, known_names: Sequence[str] = ()) -> Redaction:
    """Hide structured personal data. ``known_names`` is for name masking (not built yet)."""
    del known_names  # names and addresses arrive in RED-AUDIT PR b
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
    return Redaction(text=out, counts=dict(found))


def _count(found: "Counter[PiiClass]", cls: PiiClass, value: str) -> str:
    found[cls] += 1
    return value


def mask_pii(text: str) -> str:
    """The masked text only (the name callers already use)."""
    return redact(text).text
