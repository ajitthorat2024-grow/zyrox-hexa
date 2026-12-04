"""The spam and automated-mail filters that need no network (Developer Guide 9.5).

Pure functions: facts in, a verdict out. F1 reads sender-authentication results, F3 the header
signals, F4 the tenant block list. F2 (Rspamd) and F5 (our own score) stay off in M3 (ADR-0007).
Order is cheapest and most certain first; the first filter that decides ends the run.
"""

from dataclasses import dataclass, field
from typing import Any, Literal

Verdict = Literal["clean", "spam", "automated", "suspect"]
Reason = Literal["spam", "phishing", "virus", "auto_reply", "bounce", "newsletter"]

_BULK = {"bulk", "list", "junk"}


@dataclass(frozen=True)
class Decision:
    verdict: Verdict
    reason: Reason | None = None
    score: float | None = None
    filters: list[str] = field(default_factory=list)  # which filters fired, by name


CLEAN = Decision("clean")


def blocked(sender: str, patterns: list[str]) -> bool:
    """F4: an address or an `@domain` pattern, compared without regard to case."""
    address = sender.strip().lower()
    domain = "@" + address.rpartition("@")[2]
    return any(p.strip().lower() in (address, domain) for p in patterns)


def header_rules(signals: dict[str, Any]) -> Decision | None:
    """F3: mail that a machine sent. Never answered, never sent to the AI."""
    if signals.get("delivery_report"):
        return Decision("automated", "bounce", 90.0, ["F3:delivery_report"])
    if signals.get("auto_submitted") or signals.get("autoreply_header"):
        return Decision("automated", "auto_reply", 90.0, ["F3:auto_reply_header"])
    if signals.get("return_path_null") and signals.get("no_reply_sender"):
        return Decision("automated", "bounce", 90.0, ["F3:bounce_sender"])
    if (
        signals.get("list_unsubscribe")
        or signals.get("list_id")
        or signals.get("precedence") in _BULK
    ):
        return Decision("automated", "newsletter", 80.0, ["F3:bulk_headers"])
    if signals.get("return_path_null"):
        return Decision("automated", "bounce", 70.0, ["F3:null_return_path"])
    if signals.get("no_reply_sender") and not signals.get("in_reply_to"):
        return Decision("automated", "auto_reply", 60.0, ["F3:no_reply_sender"])
    return None


def sender_authentication(results: dict[str, str]) -> Decision | None:
    """F1: what the receiving provider already worked out about who really sent the mail.

    One failure is common (forwarding breaks SPF), so it only makes mail SUSPECT, which a person
    still sees and the AI still reads. All three failing is a forged sender.
    """
    failed = [
        name for name in ("spf", "dkim", "dmarc") if results.get(name) in ("fail", "softfail")
    ]
    if results.get("dmarc") == "fail" and len(failed) == 3:
        return Decision("suspect", "phishing", 70.0, ["F1:forged_sender"])
    if results.get("dmarc") == "fail":
        return Decision("suspect", "spam", 40.0, ["F1:dmarc_fail"])
    return None


def decide(
    sender: str, signals: dict[str, Any], results: dict[str, str], blocklist: list[str]
) -> Decision:
    if blocked(sender, blocklist):
        return Decision("spam", "spam", 100.0, ["F4:blocklist"])
    return header_rules(signals) or sender_authentication(results) or CLEAN
