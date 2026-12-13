"""G3 before the LLM: mask personal numbers and spot prompt injection (ADR-0013).

Masking lives in ``zyrox.guardrails.redact`` (ADR-0024); ``mask_pii`` is re-exported here so old
imports keep working. The injection score is a cheap phrase check, not a model: a high score only
ever sends the message to a person.
"""

import re

from zyrox.guardrails.redact import mask_pii

__all__ = ["INJECTION_THRESHOLD", "injection_score", "mask_pii"]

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


def injection_score(text: str) -> int:
    """How many different injection phrases appear. 0 is the normal case."""
    return sum(1 for pattern in _INJECTION if pattern.search(text))
