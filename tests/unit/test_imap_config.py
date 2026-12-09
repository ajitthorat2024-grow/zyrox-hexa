"""Mailbox settings, bookmarks and secret references (ADR-0008)."""

import pytest

from zyrox.common import secrets
from zyrox.common.config import Settings
from zyrox.connectors import imap


def test_a_bookmark_is_validity_and_next_uid() -> None:
    assert imap.parse_cursor("1796811555:42") == (1796811555, 42)
    assert imap.make_cursor(7, 9) == "7:9"
    for bad in (None, "", "abc", "5", "5:x", ":3"):
        assert imap.parse_cursor(bad) is None


def test_settings_have_safe_defaults() -> None:
    config = imap.ImapConfig.from_json({"host": "imap.example.test", "username": "u"})
    assert (config.port, config.folder, config.tls, config.initial_days) == (993, "INBOX", "ssl", 7)


@pytest.mark.parametrize(
    "data",
    [
        {},
        {"host": "h"},
        {"host": "h", "username": "u", "port": "not-a-number"},
        {"host": "h", "username": "u", "tls": "plain"},
        {"host": "h", "username": "u", "initial_days": 0},
        {"host": "h", "username": "u", "initial_days": 500},
    ],
)
def test_bad_settings_are_refused(data: dict[str, object]) -> None:
    with pytest.raises(imap.ImapConfigError):
        imap.ImapConfig.from_json(data)


def test_unencrypted_imap_is_refused_outside_a_local_machine(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    data = {"host": "h", "username": "u", "tls": "none"}
    monkeypatch.setattr(
        imap, "get_settings", lambda: Settings(environment="production", app_secret_key="x" * 40)
    )
    with pytest.raises(imap.ImapConfigError):
        imap.ImapConfig.from_json(data)
    monkeypatch.setattr(imap, "get_settings", lambda: Settings(environment="local"))
    assert imap.ImapConfig.from_json(data).tls == "none"


def test_secrets_come_from_a_reference_and_say_nothing_when_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ZYROX_TEST_SECRET", "s3cret-value")
    assert secrets.resolve("env:ZYROX_TEST_SECRET") == "s3cret-value"
    for bad in (None, "", "env:", "env:ZYROX_NOT_SET", "vault:thing", "plain-password"):
        with pytest.raises(secrets.SecretUnavailable) as error:
            secrets.resolve(bad)
        assert "s3cret" not in str(error.value)
