"""Facts read from mail headers: sender authentication, and signals for the spam filter.

Only fixed, small values come out of here. Header text itself is never stored (ADR-0006).
"""

import re
from email.message import EmailMessage
from typing import Any

_RESULTS = {"pass", "fail", "softfail", "neutral", "none", "temperror", "permerror", "policy"}
_CHECK = re.compile(r"\b(spf|dkim|dmarc)\s*=\s*([a-z]+)", re.I)
_RECEIVED_SPF = re.compile(r"^\s*([a-z]+)\b", re.I)
_NO_REPLY = re.compile(
    r"^(no[-_.]?reply|do[-_.]?not[-_.]?reply|mailer-daemon|postmaster|bounces?|notifications?)\b",
    re.I,
)


def _header(message: EmailMessage, name: str) -> str | None:
    try:
        value = message[name]
    except Exception:
        return None
    return None if value is None else str(value)


def _all(message: EmailMessage, name: str) -> list[str]:
    try:
        return [str(v) for v in (message.get_all(name) or [])]
    except Exception:
        return []


def _clean(value: str) -> str:
    value = value.lower()
    return value if value in _RESULTS else "unknown"


def auth_results(message: EmailMessage) -> dict[str, str]:
    """SPF, DKIM and DMARC results from the topmost Authentication-Results header.

    The receiving provider adds its own header on top; a sender can forge lower ones, so only the
    first is read. An absent result is absent from the answer, not "none".
    """
    found: dict[str, str] = {}
    headers = _all(message, "Authentication-Results")
    if headers:
        for name, value in _CHECK.findall(headers[0]):
            name, value = name.lower(), _clean(value)
            if name == "dkim" and found.get("dkim") == "pass":
                continue  # a message can carry several signatures; one good one is enough
            if name not in found or (name == "dkim" and value == "pass"):
                found[name] = value
    if "spf" not in found:
        spf = _all(message, "Received-SPF")
        match = _RECEIVED_SPF.match(spf[0]) if spf else None
        if match:
            found["spf"] = _clean(match.group(1))
    return found


def signals(message: EmailMessage) -> dict[str, Any]:
    """What the automated-mail rules (filter F3) look at, as plain booleans and short tokens."""
    auto_submitted = (_header(message, "Auto-Submitted") or "").strip().lower().split(";")[0]
    precedence = (_header(message, "Precedence") or "").strip().lower()
    from_header = _header(message, "From") or ""
    local = re.sub(r"^.*?<", "", from_header).strip().split("@")[0]
    content_type = message.get_content_type() if message.get("Content-Type") else "text/plain"
    report_type = str(message.get_param("report-type") or "").lower()
    return {
        "auto_submitted": auto_submitted if auto_submitted not in ("", "no") else None,
        "precedence": precedence if precedence in ("bulk", "list", "junk", "auto_reply") else None,
        "list_unsubscribe": _header(message, "List-Unsubscribe") is not None,
        "list_id": _header(message, "List-Id") is not None,
        "autoreply_header": any(
            _header(message, h) is not None
            for h in ("X-Autoreply", "X-Autorespond", "X-Auto-Response-Suppress")
        ),
        "return_path_null": (_header(message, "Return-Path") or "").strip() == "<>",
        "no_reply_sender": bool(_NO_REPLY.match(local.strip('<>" '))),
        "delivery_report": content_type == "multipart/report"
        and report_type in ("delivery-status", "disposition-notification"),
        "in_reply_to": _header(message, "In-Reply-To") is not None,
    }
