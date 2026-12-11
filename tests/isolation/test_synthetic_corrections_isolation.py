"""SYN1d: corrections rows with a synthetic source stay inside their tenant (RLS)."""

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import cast
from uuid import UUID

import pytest
from sqlalchemy import CursorResult, Engine, text
from sqlalchemy.exc import DBAPIError

from tests.integration.conftest import make_person  # noqa: F401 (fixture)
from tests.integration.fast_helpers import add_account
from tests.integration.helpers import Person
from tests.integration.synthetic_helpers import add_mail, corrections_of, insert_correction, label
from zyrox.common.db import tenant_session
from zyrox.synthetic.load import load_labels


@dataclass(frozen=True)
class Pair:
    a: UUID
    b: UUID
    message_a: UUID
    message_b: UUID
    key_a: str
    key_b: str


@pytest.fixture
def pair(make_person: Callable[..., Person], owner_engine: Engine) -> Iterator[Pair]:  # noqa: F811
    one, two = make_person(role="admin"), make_person(role="admin")
    keys = ("iso-a-1", "iso-b-1")
    messages: list[UUID] = []
    try:
        for person, key in zip((one, two), keys, strict=True):
            account = add_account(owner_engine, person.tenant_id)
            message = add_mail(owner_engine, person.tenant_id, account, key)
            messages.append(message)
            insert_correction(
                owner_engine, person.tenant_id, message, source="synthetic", user=None
            )
            insert_correction(
                owner_engine,
                person.tenant_id,
                message,
                source="synthetic_eval",
                user=None,
                field="intent",
            )
        yield Pair(one.tenant_id, two.tenant_id, messages[0], messages[1], keys[0], keys[1])
    finally:
        with owner_engine.begin() as c:
            for tenant in (one.tenant_id, two.tenant_id):
                for table in (
                    "corrections",
                    "classifications",
                    "inbound_messages",
                    "channel_accounts",
                ):
                    c.execute(
                        text(f"delete from {table} where tenant_id = :t"),  # noqa: S608
                        {"t": tenant},
                    )


def test_a_tenant_cannot_read_another_tenants_synthetic_rows(
    app_engine: Engine, pair: Pair
) -> None:
    with tenant_session(app_engine, pair.b) as session:
        rows = session.execute(
            text("select source from corrections where inbound_message_id = :m"),
            {"m": pair.message_a},
        ).all()
        mine = session.execute(text("select count(*) from corrections")).scalar_one()
    assert rows == []
    assert mine == 2  # only its own two rows


def test_a_tenant_cannot_update_or_delete_another_tenants_synthetic_rows(
    app_engine: Engine, owner_engine: Engine, pair: Pair
) -> None:
    with tenant_session(app_engine, pair.b) as session:
        updated = cast(
            CursorResult[object],
            session.execute(
                text("update corrections set source = 'human' where inbound_message_id = :m"),
                {"m": pair.message_a},
            ),
        ).rowcount
    with tenant_session(app_engine, pair.b) as session:
        deleted = cast(
            CursorResult[object],
            session.execute(
                text("delete from corrections where inbound_message_id = :m"),
                {"m": pair.message_a},
            ),
        ).rowcount
    assert (updated, deleted) == (0, 0)
    sources = sorted(r[3] for r in corrections_of(owner_engine, pair.message_a))
    assert sources == ["synthetic", "synthetic_eval"]


def test_a_tenant_cannot_write_a_synthetic_row_for_another_tenant(
    app_engine: Engine, pair: Pair
) -> None:
    with pytest.raises(DBAPIError), tenant_session(app_engine, pair.b) as session:
        session.execute(
            text(
                "insert into corrections (tenant_id, inbound_message_id, user_id, field,"
                " old_value, new_value, reason, source) values (:t, :m, null, 'topic', 'A', 'B',"
                " 'x', 'synthetic')"
            ),
            {"t": pair.a, "m": pair.message_a},
        )


def test_without_a_tenant_nothing_is_visible(app_engine: Engine, pair: Pair) -> None:
    with app_engine.begin() as c:
        count = c.execute(text("select count(*) from corrections")).scalar_one()
    assert count == 0


def test_the_loader_writes_only_for_the_tenant_it_is_given(
    app_engine: Engine, owner_engine: Engine, pair: Pair
) -> None:
    # Tenant B loads a label for tenant A's message id: it is unknown there and nothing is written.
    with tenant_session(app_engine, pair.b) as session:
        report = load_labels(
            session, [label(pair.key_a, topic="Billing", intent="INVOICE_REQUEST")]
        )
    assert (report.loaded, report.unknown) == (0, 1)
    assert len(corrections_of(owner_engine, pair.message_a)) == 2  # its own two seeded rows
    assert len(corrections_of(owner_engine, pair.message_b)) == 2


def test_the_loader_for_tenant_b_does_not_touch_tenant_a_even_with_matching_ids(
    app_engine: Engine, owner_engine: Engine, pair: Pair
) -> None:
    fresh = "iso-b-2"
    account = add_account(owner_engine, pair.b)
    fresh_message = add_mail(owner_engine, pair.b, account, fresh)
    with tenant_session(app_engine, pair.b) as session:
        report = load_labels(session, [label(fresh), label(pair.key_a)])
    assert (report.loaded, report.unknown) == (1, 1)
    assert len(corrections_of(owner_engine, fresh_message)) == 2
    sources_a = sorted(r[3] for r in corrections_of(owner_engine, pair.message_a))
    assert sources_a == ["synthetic", "synthetic_eval"]  # unchanged
