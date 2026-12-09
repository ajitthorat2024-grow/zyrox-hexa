"""IMAP fetching logic against a fake imaplib client, with no server and no database."""

import imaplib
from datetime import UTC, datetime
from typing import Any

import pytest

from zyrox.connectors import imap

CONFIG = imap.ImapConfig("h", 993, "user", "INBOX", "ssl", 7)


class FakeImap:
    """Just enough of imaplib.IMAP4 for imap.fetch."""

    def __init__(self, validity: int, mails: dict[int, bytes], quirk: bool = False) -> None:
        self.validity, self.mails, self.quirk = validity, mails, quirk
        self.login_ok = True
        self.folder_ok = True
        self.searches: list[tuple[Any, ...]] = []
        self.fetched: list[int] = []
        self.closed = False

    def login(self, user: str, password: str) -> tuple[str, list[bytes]]:
        if not self.login_ok:
            raise imaplib.IMAP4.error("LOGIN failed")
        return "OK", []

    def select(self, folder: str, readonly: bool = False) -> tuple[str, list[bytes]]:
        assert readonly  # the mailbox is never opened for writing
        return ("OK" if self.folder_ok else "NO"), [b"1"]

    def response(self, name: str) -> tuple[str, list[bytes]]:
        values = {
            "UIDVALIDITY": str(self.validity),
            "UIDNEXT": str(max(self.mails, default=0) + 1),
        }
        return name, [values[name].encode()]

    def uid(self, command: str, *args: Any) -> tuple[str, list[Any]]:
        if command == "SEARCH":
            self.searches.append(args)
            if args[0] == "SINCE":
                return "OK", [b" ".join(str(u).encode() for u in sorted(self.mails))]
            low = int(args[1].split(":")[0])
            found = [u for u in sorted(self.mails) if u >= low]
            if self.quirk and not found and self.mails:
                found = [max(self.mails)]  # `n:*` always returns the last message
            return "OK", [b" ".join(str(u).encode() for u in found)]
        if args[1] == "(RFC822.SIZE)":
            wanted = [int(u) for u in args[0].split(",")]
            return "OK", [
                f"{u} (RFC822.SIZE {len(self.mails[u])} UID {u})".encode() for u in wanted
            ]
        uid = int(args[0])
        self.fetched.append(uid)
        header = f'{uid} (UID {uid} INTERNALDATE "01-Dec-2026 10:00:00 +0000" BODY[] {{1}}'.encode()
        return "OK", [(header, self.mails[uid]), b")"]

    def logout(self) -> None:
        self.closed = True


def run(fake: FakeImap, cursor: str | None, monkeypatch: pytest.MonkeyPatch) -> imap.Fetched:
    monkeypatch.setattr(imap, "_open", lambda config: fake)
    return imap.fetch(CONFIG, "pw", cursor, now=datetime(2026, 12, 9, tzinfo=UTC))


MAILS = {1: b"one", 2: b"two", 3: b"three"}


def test_the_first_check_starts_from_the_recent_window(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeImap(55, MAILS)
    result = run(fake, None, monkeypatch)
    assert result.reset is True and result.start_uid == 1
    assert [i.uid for i in result.items] == [1, 2, 3]
    assert result.items[0].message is not None and result.items[0].message.data == b"one"
    assert fake.closed


def test_a_matching_bookmark_continues_after_it_and_ignores_the_star_quirk(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = FakeImap(55, MAILS, quirk=True)
    result = run(fake, "55:4", monkeypatch)  # nothing at or after 4, but the server returns 3
    assert result.reset is False and result.items == []
    result = run(FakeImap(55, MAILS, quirk=True), "55:3", monkeypatch)
    assert [i.uid for i in result.items] == [3]


def test_a_different_uidvalidity_voids_the_bookmark(monkeypatch: pytest.MonkeyPatch) -> None:
    result = run(FakeImap(99, MAILS), "55:3", monkeypatch)
    assert result.reset is True and result.uidvalidity == 99
    assert [i.uid for i in result.items] == [1, 2, 3]  # from the recent window, not uid 3


def test_an_empty_recent_window_starts_at_the_servers_next_uid(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    result = run(FakeImap(55, {}), None, monkeypatch)
    assert (result.start_uid, result.items, result.more) == (1, [], False)


def test_the_batch_limit_is_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(imap, "BATCH", 2)
    result = run(FakeImap(55, MAILS), "55:1", monkeypatch)
    assert [i.uid for i in result.items] == [1, 2] and result.more is True


def test_a_message_over_the_limit_is_not_downloaded(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(imap, "MAX_BYTES", 4)
    fake = FakeImap(55, MAILS)
    result = run(fake, "55:1", monkeypatch)
    assert [(i.uid, i.message is None, i.size) for i in result.items] == [
        (1, False, None),
        (2, False, None),
        (3, True, 5),
    ]
    assert fake.fetched == [1, 2]  # message 3 was never downloaded


def test_a_refused_login_and_a_missing_folder_are_named_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    refused = FakeImap(55, MAILS)
    refused.login_ok = False
    with pytest.raises(imap.ImapAuthError):
        run(refused, None, monkeypatch)
    assert refused.closed
    missing = FakeImap(55, MAILS)
    missing.folder_ok = False
    with pytest.raises(imap.ImapConfigError):
        run(missing, None, monkeypatch)
