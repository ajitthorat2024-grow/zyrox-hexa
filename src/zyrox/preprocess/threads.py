"""Which conversation a message belongs to, so a reply joins the existing ticket (ADR-0006)."""

import hashlib
import re

_MESSAGE_ID = re.compile(r"<([^<>\s]+)>")


def _ids(header: str | None) -> list[str]:
    return _MESSAGE_ID.findall(header or "")


def thread_key(
    references: str | None, in_reply_to: str | None, message_id: str | None
) -> str | None:
    """`mid:` plus a hash of the conversation's first Message-ID.

    That is the oldest id in References, else the one in In-Reply-To, else this message's own, so
    a reply and the mail it answers get the same key whichever mailbox they came through. None if
    the message carries no usable id at all.
    """
    for header in (references, in_reply_to, message_id):
        found = _ids(header)
        if found:
            return "mid:" + hashlib.sha256(found[0].lower().encode()).hexdigest()[:32]
    return None
