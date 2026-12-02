"""Faithfulness check for AI replies: a reply may state only facts that its sources contain.

It is deliberately strict and simple. Every checkable claim in a reply (an amount, a count, an
order id, a date, a month or a weekday) must also appear in the facts given for that question.
It cannot judge wording or meaning, and it does not see numbers written as words. Those are
covered by the later model-graded evaluation; this check is the fast floor that runs on every PR.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from pathlib import Path

from pydantic import BaseModel

GOLDEN = Path(__file__).parent / "golden" / "questions.jsonl"

_ID = re.compile(r"\b[A-Z]{2,}-\d+\b")
_NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")
_WORDS = re.compile(
    r"\b(january|february|march|april|may|june|july|august|september|october|november|december|"
    r"monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b"
)


class Fact(BaseModel):
    source: str
    text: str


class GoldenCase(BaseModel):
    id: str
    question: str
    facts: list[Fact]
    expected_answer: str
    expected_handoff: bool


def load_golden(path: Path = GOLDEN) -> list[GoldenCase]:
    lines = path.read_text(encoding="utf-8").splitlines()
    return [GoldenCase.model_validate(json.loads(line)) for line in lines if line.strip()]


def claims(text: str) -> set[str]:
    """The checkable statements in `text`."""
    found = set(_ID.findall(text))
    rest = _ID.sub(" ", text)
    found |= {n.replace(",", "").rstrip(".") for n in _NUMBER.findall(rest)}
    found |= set(_WORDS.findall(rest.lower()))
    return found


def unsupported(reply: str, facts: list[Fact]) -> set[str]:
    """Claims in the reply that none of the facts contains. Empty means faithful."""
    allowed: set[str] = set()
    for fact in facts:
        allowed |= claims(fact.text)
    return claims(reply) - allowed


Composer = Callable[[str, list[Fact]], str]


def failures(compose: Composer, cases: list[GoldenCase]) -> dict[str, set[str]]:
    """Run a reply writer over the golden set; map each failing case id to its invented claims."""
    result: dict[str, set[str]] = {}
    for case in cases:
        invented = unsupported(compose(case.question, case.facts), case.facts)
        if invented:
            result[case.id] = invented
    return result
