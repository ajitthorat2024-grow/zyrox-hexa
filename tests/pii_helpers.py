"""Shared helpers for the RED-AUDIT leak tests (ADR-0024). Invented data only (ADR-0012).

The raw values come from `tests/fixtures/pii_samples.json`. A text "leaks" when any raw value
appears in it as written.
"""

import json
from pathlib import Path
from typing import Any

FIXTURE = Path(__file__).parent / "fixtures" / "pii_samples.json"
_DATA = json.loads(FIXTURE.read_text(encoding="utf-8"))
BY_ID: dict[str, dict[str, Any]] = {s["id"]: s for s in _DATA["positives"]}

# A cross-section: every structured class, a cued name in English, Hinglish and Devanagari, an
# address in the same three, a cued PIN, Devanagari digits. No sample here needs `known_names`.
CROSS_SECTION = [
    "email-01",
    "upi-01",
    "phone-01",
    "phone-05",  # Devanagari digits
    "card-01",
    "aadhaar-01",
    "aadhaar-03",  # Devanagari digits
    "pan-01",
    "bank-01",  # account and IFSC
    "multi-01",
    "name-greeting-01",
    "name-myname-01",
    "name-hinglish-01",
    "name-hindi-01",
    "addr-flat-01",
    "addr-hinglish-01",
    "addr-hindi-01",
    "pin-cue-01",
    "pin-hindi-01",
]
# These two only mask a name that is passed as `known_names`.
KNOWN_NAME_SAMPLES = ("name-known-sender-01", "name-known-customer-01")


def text_of(sample_id: str) -> str:
    return str(BY_ID[sample_id]["text"])


def values_of(sample_id: str) -> list[str]:
    return [str(i["value"]) for i in BY_ID[sample_id]["pii"]]


def all_values(ids: list[str] | None = None) -> list[str]:
    return [v for i in (ids or CROSS_SECTION) for v in values_of(i)]


def tainted_text(ids: list[str] | None = None) -> str:
    """One text holding every sample of the cross-section, one per line."""
    return "\n".join(text_of(i) for i in (ids or CROSS_SECTION))


def leaks(haystack: str, values: list[str] | None = None) -> list[str]:
    """The raw values that appear in `haystack` (empty means clean)."""
    return [v for v in (values if values is not None else all_values()) if v in haystack]
