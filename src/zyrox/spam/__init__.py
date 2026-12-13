"""Layer 3a: spam and automated-mail filters."""

from zyrox.spam.filters import Decision, content_rules, decide
from zyrox.spam.service import block_sender, list_spam, make_handler, release, stats

__all__ = [
    "Decision",
    "block_sender",
    "content_rules",
    "decide",
    "list_spam",
    "make_handler",
    "release",
    "stats",
]
