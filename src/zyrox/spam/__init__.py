"""Layer 3a: spam and automated-mail filters."""

from zyrox.spam.filters import Decision, decide
from zyrox.spam.service import block_sender, list_spam, make_handler, release, stats

__all__ = ["Decision", "block_sender", "decide", "list_spam", "make_handler", "release", "stats"]
