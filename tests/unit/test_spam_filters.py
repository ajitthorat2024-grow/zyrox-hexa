"""The spam filters on facts read from the sample emails (ADR-0007)."""

from pathlib import Path

from zyrox.preprocess.service import preprocess
from zyrox.spam.filters import blocked, decide, header_rules, sender_authentication

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "emails"


def check(name: str, blocklist: list[str] | None = None):  # type: ignore[no-untyped-def]
    result = preprocess((FIXTURES / f"{name}.eml").read_bytes())
    return decide(
        "someone@example.test", result.document["signals"], result.auth_results, blocklist or []
    )


def test_an_ordinary_customer_mail_is_clean() -> None:
    assert check("gmail_reply_plain").verdict == "clean"
    assert check("hindi").verdict == "clean"


def test_an_auto_reply_is_automated_and_never_answered() -> None:
    decision = check("auto_reply")
    assert (decision.verdict, decision.reason) == ("automated", "auto_reply")


def test_a_delivery_report_is_a_bounce() -> None:
    assert header_rules({"delivery_report": True}).reason == "bounce"  # type: ignore[union-attr]
    assert header_rules({"return_path_null": True, "no_reply_sender": True}).reason == "bounce"  # type: ignore[union-attr]


def test_bulk_headers_make_a_newsletter() -> None:
    for signals in ({"list_unsubscribe": True}, {"list_id": True}, {"precedence": "bulk"}):
        assert header_rules(signals).reason == "newsletter"  # type: ignore[union-attr]


def test_a_reply_from_a_noreply_address_is_not_stopped() -> None:
    assert header_rules({"no_reply_sender": True, "in_reply_to": True}) is None


def test_blocklist_matches_address_and_domain_ignoring_case() -> None:
    assert blocked("Bad@Spam.example", ["bad@spam.example"])
    assert blocked("anyone@spam.example", ["@spam.example"])
    assert not blocked("anyone@notspam.example", ["@spam.example"])
    assert check("gmail_reply_plain", ["@other.test"]).verdict == "clean"
    assert decide("a@bad.test", {}, {}, ["@bad.test"]).filters == ["F4:blocklist"]


def test_the_blocklist_beats_everything() -> None:
    decision = decide("a@bad.test", {"list_unsubscribe": True}, {}, ["a@bad.test"])
    assert (decision.verdict, decision.reason) == ("spam", "spam")


def test_a_forged_sender_is_suspect_not_spam() -> None:
    forged = {"spf": "fail", "dkim": "fail", "dmarc": "fail"}
    assert sender_authentication(forged).verdict == "suspect"  # type: ignore[union-attr]
    assert sender_authentication({"dmarc": "fail", "spf": "pass"}).reason == "spam"  # type: ignore[union-attr]
    assert sender_authentication({"spf": "fail"}) is None
    assert sender_authentication({}) is None
    assert check("authentication_results").verdict == "suspect"  # dmarc=fail in the fixture
