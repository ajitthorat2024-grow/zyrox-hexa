"""Preprocessing on real-shaped mail (ADR-0006): quotes, HTML, language, threads, header facts."""

from pathlib import Path

import pytest

from zyrox.preprocess.htmltext import html_to_text
from zyrox.preprocess.service import preprocess
from zyrox.preprocess.threads import thread_key

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "emails"


def run(name: str):  # type: ignore[no-untyped-def]
    return preprocess((FIXTURES / f"{name}.eml").read_bytes())


def reply(name: str) -> str:
    return str(run(name).document["reply"])


@pytest.mark.parametrize(
    ("name", "kept", "gone"),
    [
        ("gmail_reply_plain", "no refund", "We have started"),
        ("outlook_reply", "cancel the order", "delayed by two days"),
        ("outlook_reply_block", "go ahead", "reschedule"),
        ("gmail_reply_html", "call me back", "tomorrow"),
    ],
)
def test_the_old_mail_is_cut_off_and_kept_separately(name: str, kept: str, gone: str) -> None:
    result = run(name)
    assert kept in result.document["reply"]
    assert gone not in result.document["reply"]
    assert gone in result.document["quoted"]


def test_a_forward_is_never_cut() -> None:
    result = run("forwarded_chain")
    assert result.document["is_forward"] is True
    assert "charged twice" in result.document["reply"]


def test_inline_answers_are_not_cut() -> None:
    text = reply("inline_reply")
    assert "Yes it is correct." in text
    assert "No thanks." in text


def test_html_only_mail_becomes_readable_text() -> None:
    result = run("html_only")
    text = result.document["reply"]
    assert result.document["body_source"] == "html"
    assert "#5521 & #5522" in text
    assert "alert" not in text
    assert "color:red" not in text
    assert "Shoes" in text


def test_signatures_are_split_off() -> None:
    assert "Senior Buyer" not in reply("signature_delimiter")
    assert "Senior Buyer" in run("signature_delimiter").document["signature"]
    assert "iPhone" not in reply("mobile_signature")
    assert "invoice for order 4410" in reply("mobile_signature")


@pytest.mark.parametrize(
    ("name", "language"),
    [("hindi", "hi"), ("marathi", "mr"), ("gmail_reply_plain", "en")],
)
def test_the_language_is_detected(name: str, language: str) -> None:
    assert run(name).language == language


def test_a_mail_with_only_an_image_has_no_text_but_an_attachment() -> None:
    result = run("image_only")
    assert result.has_attachments is True
    assert result.document["reply"] == ""
    assert result.language is None


def test_replies_share_a_thread_with_the_first_mail() -> None:
    first = thread_key(None, None, "<orig1@acme.example>")
    assert run("gmail_reply_plain").thread_key == first
    assert run("gmail_reply_html").thread_key == thread_key("<root4@acme.example>", None, None)
    assert first is not None and first.startswith("mid:")


def test_the_thread_key_is_none_without_any_id() -> None:
    assert thread_key(None, None, None) is None


def test_only_the_topmost_authentication_results_header_counts() -> None:
    assert run("authentication_results").auth_results == {
        "spf": "softfail",
        "dkim": "pass",
        "dmarc": "fail",
    }


def test_header_signals_are_read_for_the_spam_filter() -> None:
    found = run("auto_reply").document["signals"]
    assert found["auto_submitted"] == "auto-replied"
    assert found["list_unsubscribe"] is True
    assert found["return_path_null"] is True
    assert found["no_reply_sender"] is True


def test_bad_charset_does_not_lose_the_mail() -> None:
    raw = (
        b"From: a@example.test\r\nSubject: hi\r\nMIME-Version: 1.0\r\n"
        b"Content-Type: text/plain; charset=made-up-9\r\n\r\nPlease help with my order.\r\n"
    )
    assert "Please help" in preprocess(raw).document["reply"]


def test_garbage_does_not_raise() -> None:
    assert preprocess(b"\x00\x01\x02").document["reply"] is not None


def test_a_reply_that_would_be_empty_falls_back_to_the_whole_text() -> None:
    raw = b"From: a@example.test\r\nSubject: Re: x\r\n\r\n> only quoted text here\r\n"
    assert "only quoted" in preprocess(raw).document["reply"]


def test_html_scripts_and_styles_are_dropped() -> None:
    assert html_to_text("<style>a{}</style><p>Hi</p><script>x()</script>").strip() == "Hi"
