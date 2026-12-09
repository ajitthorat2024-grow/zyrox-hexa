"""Layer 4: rules, fast ML model, LLM fallback (ADR-0013). The fast ML tier comes in a later PR."""

from zyrox.classify.corrections import correct, examples
from zyrox.classify.service import Decision, answer_model, decide, make_handler
from zyrox.classify.topics import DEFAULT_TOPICS, INTENTS, OTHER, ensure_topics

__all__ = [
    "DEFAULT_TOPICS",
    "INTENTS",
    "OTHER",
    "Decision",
    "answer_model",
    "correct",
    "decide",
    "ensure_topics",
    "examples",
    "make_handler",
]
