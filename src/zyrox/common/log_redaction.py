"""Keep one-time OAuth values out of access logs (CLAUDE.md rule 5)."""

import logging
import re

SENSITIVE_PARAMS = (
    "code",
    "q",  # the mail search text: an email address or a phone number
    "state",
    "id_token",
    "access_token",
    "refresh_token",
    "error_description",
)
_PATTERN = re.compile(r"(?<![A-Za-z0-9_])(" + "|".join(SENSITIVE_PARAMS) + r")=[^&\s\"']*")


def redact(text: str) -> str:
    """Replace the value of each sensitive query parameter with REDACTED."""
    return _PATTERN.sub(r"\1=REDACTED", text)


class RedactQueryFilter(logging.Filter):
    """Redacts in place: uvicorn's access record holds the path and query as an argument."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = redact(record.msg)
        if isinstance(record.args, tuple):
            record.args = tuple(redact(a) if isinstance(a, str) else a for a in record.args)
        return True
