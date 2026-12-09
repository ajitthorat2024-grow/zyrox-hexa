"""G3 before the LLM: mask personal numbers and spot prompt injection (ADR-0013).

Masking is a Python twin of the dashboard's Redact PII (apps/dashboard/src/lib/redact.ts): emails
keep their first letters, runs of 9 or more digits keep the last 2 (4 for card-length runs). Order
numbers, dates and prices are left alone because the classifier needs them. The injection score is
a cheap phrase check, not a model: a high score only ever sends the message to a person.
"""

import re

_EMAIL = re.compile(
    r"([A-Za-z0-9._%+-])[A-Za-z0-9._%+-]*@([A-Za-z0-9])[A-Za-z0-9-]*((?:\.[A-Za-z0-9-]+)+)"
)
_NUMBER = re.compile(r"\+?\d(?:[ -]?\d){8,}")
_DOT = "*"

_INJECTION = tuple(
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"ignore (all |any )?(the )?(previous|prior|above|earlier) (instructions|rules|prompts?)",
        r"disregard (all |any )?(the )?(previous|prior|above|earlier|your) ",
        r"\b(system|developer) prompt\b",
        r"\b(you are now|from now on,? you are|you must now be) (a|an|the)\b",
        r"\b(you (must|will|should)|please|now) act as\b",
        r"\bact as (an? )?(ai|assistant|chatbot|bot|language model|system|developer)\b",
        r"reveal (your|the) (instructions|prompt|rules)",
        r"<\s*/?\s*(email|system|assistant|instructions?)\s*>",
        r"\bjailbreak\b",
        r"do not (tell|inform|alert) (the )?(human|agent|reviewer|team)",
    )
)
INJECTION_THRESHOLD = 1


def mask_pii(text: str) -> str:
    text = _EMAIL.sub(lambda m: f"{m[1]}{_DOT * 3}@{m[2]}{_DOT * 3}{m[3]}", text)

    def number(match: re.Match[str]) -> str:
        digits = re.sub(r"\D", "", match[0])
        keep = 4 if 13 <= len(digits) <= 19 else 2
        return _DOT * max(len(digits) - keep, 1) + digits[-keep:]

    return _NUMBER.sub(number, text)


def injection_score(text: str) -> int:
    """How many different injection phrases appear. 0 is the normal case."""
    return sum(1 for pattern in _INJECTION if pattern.search(text))
