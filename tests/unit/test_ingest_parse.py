import pytest

from zyrox.common.config import get_settings
from zyrox.connectors import rest
from zyrox.ingest import parse_headers

MAIL = (
    b"From: Asha Rao <asha@example.test>\r\nSubject: Hello\r\nMessage-ID: <m1@x.test>\r\n\r\nHi\r\n"
)


def test_the_sender_subject_and_id_are_read() -> None:
    parsed = parse_headers(MAIL)
    assert (parsed.from_addr, parsed.from_name) == ("asha@example.test", "Asha Rao")
    assert (parsed.subject, parsed.rfc822_message_id) == ("Hello", "<m1@x.test>")
    assert parsed.has_attachments is False


def test_an_attachment_is_noticed() -> None:
    with_file = (
        b"From: a@example.test\r\nSubject: s\r\nMIME-Version: 1.0\r\n"
        b'Content-Type: multipart/mixed; boundary="B"\r\n\r\n--B\r\n'
        b"Content-Type: text/plain\r\n\r\nbody\r\n--B\r\n"
        b"Content-Type: application/pdf\r\n"
        b'Content-Disposition: attachment; filename="a.pdf"\r\n\r\n'
        b"%PDF\r\n--B--\r\n"
    )
    assert parse_headers(with_file).has_attachments is True


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"\x00\x01\x02 binary rubbish",
        b"Subject: no sender\r\n\r\nbody",
        b"From: not an address\r\n\r\nx",
    ],
)
def test_unreadable_mail_has_no_sender_and_never_raises(data: bytes) -> None:
    assert parse_headers(data).from_addr is None


def test_a_very_long_subject_is_cut() -> None:
    long = b"From: a@example.test\r\nSubject: " + b"x" * 5000 + b"\r\n\r\nbody"
    assert len(parse_headers(long).subject) <= 998


def test_json_becomes_a_readable_message() -> None:
    data = rest.json_to_rfc822("Ravi <ravi@example.test>", "Hi", "Hello there", external_id="e1")
    parsed = parse_headers(data)
    assert (parsed.from_addr, parsed.subject) == ("ravi@example.test", "Hi")
    assert b"Hello there" in data


def test_a_header_with_a_line_break_is_refused() -> None:
    with pytest.raises(ValueError):
        rest.json_to_rfc822("a@example.test", "x\r\nBcc: evil@example.test", "body")


def test_keys_are_long_random_and_hashed() -> None:
    first, second = rest.new_api_key(), rest.new_api_key()
    assert first != second
    assert first.startswith("zyx_")
    assert len(first) >= 40
    assert rest.hash_key(first) != first
    assert len(rest.hash_key(first)) == 64
    assert rest.hash_key(first) == rest.hash_key(first)


def test_the_hash_depends_on_the_server_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    key = rest.new_api_key()
    before = rest.hash_key(key)
    monkeypatch.setenv("APP_SECRET_KEY", "a-different-secret")
    get_settings.cache_clear()
    try:
        assert rest.hash_key(key) != before
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()
