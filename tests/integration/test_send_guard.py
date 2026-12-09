"""Draft-only mailboxes can never send (ADR-0012)."""

import functools
from collections.abc import Callable, Iterator
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Engine, text

from tests.integration.helpers import Person
from zyrox.connectors import gmail, rest
from zyrox.effects import SendBlocked, dispatch, send_mode


@pytest.fixture
def accounts(
    make_person: Callable[..., Person], app_engine: Engine, owner_engine: Engine
) -> Iterator[tuple[Person, dict[str, UUID]]]:
    person = make_person(role="admin")
    found = {
        "gmail": gmail.connect_account(app_engine, person.tenant_id, "me@gmail.test", "r"),
        "rest": rest.create_account(app_engine, person.tenant_id, f"in-{uuid4().hex[:6]}@a.test")[
            0
        ],
    }
    yield person, found
    with owner_engine.begin() as c:
        for table in ("jobs", "sync_cursors", "channel_accounts"):
            c.execute(text(f"delete from {table} where tenant_id = :t"), {"t": person.tenant_id})  # noqa: S608


def test_every_new_mailbox_is_draft_only(
    accounts: tuple[Person, dict[str, UUID]], app_engine: Engine
) -> None:
    person, found = accounts
    for account in found.values():
        assert send_mode(app_engine, person.tenant_id, account) == "draft_only"


def test_nothing_is_sent_from_a_draft_only_mailbox(
    accounts: tuple[Person, dict[str, UUID]], app_engine: Engine, owner_engine: Engine
) -> None:
    person, found = accounts
    sent: list[str] = []
    for name, account in found.items():
        with pytest.raises(SendBlocked):
            dispatch(app_engine, person.tenant_id, account, functools.partial(sent.append, name))
    assert sent == []  # the sender was never even called
    with owner_engine.connect() as c:
        blocked = c.execute(
            text(
                "select count(*), min(actor_kind), min(result) from audit_events"
                " where tenant_id = :t and action = 'send.blocked'"
            ),
            {"t": person.tenant_id},
        ).one()
    assert tuple(blocked) == (2, "system", "blocked")


def test_an_unknown_mailbox_is_treated_as_draft_only(
    accounts: tuple[Person, dict[str, UUID]], app_engine: Engine
) -> None:
    person, _ = accounts
    sent: list[int] = []
    with pytest.raises(SendBlocked):
        dispatch(app_engine, person.tenant_id, uuid4(), lambda: sent.append(1))
    assert sent == []


def test_another_tenants_live_mailbox_does_not_unlock_this_one(
    accounts: tuple[Person, dict[str, UUID]],
    app_engine: Engine,
    owner_engine: Engine,
    make_person: Callable[..., Person],
) -> None:
    person, found = accounts
    other = make_person(role="admin")
    other_account = gmail.connect_account(app_engine, other.tenant_id, "o@gmail.test", "r")
    with owner_engine.begin() as c:
        c.execute(
            text("update channel_accounts set send_mode = 'live' where id = :a"),
            {"a": other_account},
        )
    sent: list[int] = []
    with pytest.raises(SendBlocked):  # asking with the wrong tenant: RLS hides the row
        dispatch(app_engine, person.tenant_id, other_account, lambda: sent.append(1))
    assert sent == []
    dispatch(app_engine, other.tenant_id, other_account, lambda: sent.append(1))
    assert sent == [1]  # only an explicitly live mailbox sends
    with owner_engine.begin() as c:
        for table in ("jobs", "sync_cursors", "channel_accounts"):
            c.execute(text(f"delete from {table} where tenant_id = :t"), {"t": other.tenant_id})  # noqa: S608
    assert found


def test_the_database_refuses_an_unknown_mode(
    accounts: tuple[Person, dict[str, UUID]], owner_engine: Engine
) -> None:
    _, found = accounts
    with (
        pytest.raises(Exception, match="send_mode"),
        owner_engine.begin() as c,
    ):
        c.execute(
            text("update channel_accounts set send_mode = 'yolo' where id = :a"),
            {"a": found["gmail"]},
        )
