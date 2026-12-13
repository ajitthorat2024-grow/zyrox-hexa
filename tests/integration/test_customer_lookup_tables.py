"""M4.5a: migration 0021 (`customer_sources`, `customer_links`) behaves as ADR-0023 says."""

import json
from collections.abc import Callable, Iterator
from uuid import UUID

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import IntegrityError

from tests.integration.conftest import make_person  # noqa: F401 (fixture)
from tests.integration.customer_helpers import (
    DEMO_MAPPING,
    Pair,
    add_link,
    add_source,
    pair,  # noqa: F401 (fixture)
    purge,
)
from tests.integration.fast_helpers import add_account, add_message
from tests.integration.helpers import Person

# What a link may hold: ids and the method. Never a name, email, phone, total or text.
LINK_COLUMNS = {
    "message_id",
    "tenant_id",
    "customer_source_id",
    "customer_ref",
    "match_method",
    "owner_verified",
    "created_at",
}
SOURCE_COLUMNS = {
    "id",
    "tenant_id",
    "type",
    "display_name",
    "secret_ref",
    "mapping",
    "status",
    "readonly_verified_at",
    "customer_count",
    "last_sync_at",
    "created_at",
    "updated_at",
}


def columns(owner: Engine, table: str) -> set[str]:
    with owner.connect() as c:
        return {
            r[0]
            for r in c.execute(
                text(
                    "select column_name from information_schema.columns"
                    " where table_schema = 'public' and table_name = :t"
                ),
                {"t": table},
            )
        }


@pytest.fixture
def solo(make_person: Callable[..., Person], owner_engine: Engine) -> Iterator[UUID]:  # noqa: F811
    person = make_person(role="admin")
    try:
        yield person.tenant_id
    finally:
        purge(owner_engine, [person.tenant_id])


def new_message(owner: Engine, tenant: UUID) -> UUID:
    return add_message(owner, tenant, add_account(owner, tenant))


def test_customer_links_holds_ids_and_the_method_only(owner_engine: Engine) -> None:
    assert columns(owner_engine, "customer_links") == LINK_COLUMNS


def test_customer_sources_has_the_documented_columns(owner_engine: Engine) -> None:
    assert columns(owner_engine, "customer_sources") == SOURCE_COLUMNS


def test_the_source_has_no_column_for_a_password(owner_engine: Engine) -> None:
    for name in columns(owner_engine, "customer_sources"):
        assert "password" not in name
        assert name != "dsn"


def test_a_new_source_is_pending_and_unverified(owner_engine: Engine, solo: UUID) -> None:
    source = add_source(owner_engine, solo)
    with owner_engine.connect() as c:
        row = c.execute(
            text(
                "select status, readonly_verified_at, customer_count, last_sync_at"
                " from customer_sources where id = :i"
            ),
            {"i": source},
        ).one()
    assert tuple(row) == ("pending", None, None, None)


@pytest.mark.parametrize(
    "bad",
    [
        {"status": "bogus"},
        {"type": "mysql"},
        {"type": "csv"},
    ],
)
def test_a_source_rejects_unknown_type_or_status(
    owner_engine: Engine, solo: UUID, bad: dict[str, str]
) -> None:
    values = {"type": "postgres", "status": "pending", **bad}
    with pytest.raises(IntegrityError), owner_engine.begin() as c:
        c.execute(
            text(
                "insert into customer_sources (tenant_id, type, display_name, secret_ref, mapping,"
                " status) values (:t, :ty, 'x', 'env:X', cast(:m as jsonb), :st)"
            ),
            {"t": solo, "ty": values["type"], "st": values["status"], "m": json.dumps({})},
        )


def test_only_one_source_per_tenant_may_be_active(owner_engine: Engine, solo: UUID) -> None:
    add_source(owner_engine, solo, status="active", name="First")
    with pytest.raises(IntegrityError):
        add_source(owner_engine, solo, status="active", name="Second")


def test_a_tenant_may_hold_several_inactive_sources(owner_engine: Engine, solo: UUID) -> None:
    add_source(owner_engine, solo, status="active", name="First")
    add_source(owner_engine, solo, status="pending", name="Second")
    add_source(owner_engine, solo, status="failed", name="Third")
    with owner_engine.connect() as c:
        n = c.execute(
            text("select count(*) from customer_sources where tenant_id = :t"), {"t": solo}
        ).scalar_one()
    assert n == 3


def test_a_link_rejects_an_unknown_method(owner_engine: Engine, solo: UUID) -> None:
    source = add_source(owner_engine, solo)
    message = new_message(owner_engine, solo)
    with pytest.raises(IntegrityError):
        add_link(owner_engine, solo, message, source, method="guess")


@pytest.mark.parametrize("method", ["email", "order_id", "phone"])
def test_a_real_match_needs_a_customer_ref(owner_engine: Engine, solo: UUID, method: str) -> None:
    source = add_source(owner_engine, solo)
    message = new_message(owner_engine, solo)
    with pytest.raises(IntegrityError):
        add_link(owner_engine, solo, message, source, method=method, ref=None)


def test_no_match_is_stored_without_a_ref_and_unverified(owner_engine: Engine, solo: UUID) -> None:
    source = add_source(owner_engine, solo)
    message = new_message(owner_engine, solo)
    with owner_engine.begin() as c:
        c.execute(
            text(
                "insert into customer_links (message_id, tenant_id, customer_source_id,"
                " match_method) values (:m, :t, :s, 'none')"
            ),
            {"m": message, "t": solo, "s": source},
        )
        row = c.execute(
            text("select customer_ref, owner_verified from customer_links where message_id = :m"),
            {"m": message},
        ).one()
    assert tuple(row) == (None, False)


def test_a_message_has_at_most_one_link(owner_engine: Engine, solo: UUID) -> None:
    source = add_source(owner_engine, solo)
    message = new_message(owner_engine, solo)
    add_link(owner_engine, solo, message, source)
    with pytest.raises(IntegrityError):
        add_link(owner_engine, solo, message, source, ref="CUST-0009")


def link_count(owner: Engine, tenant: UUID) -> int:
    with owner.connect() as c:
        return int(
            c.execute(
                text("select count(*) from customer_links where tenant_id = :t"), {"t": tenant}
            ).scalar_one()
        )


def test_deleting_a_message_deletes_its_link(owner_engine: Engine, solo: UUID) -> None:
    source = add_source(owner_engine, solo)
    kept, gone = new_message(owner_engine, solo), new_message(owner_engine, solo)
    add_link(owner_engine, solo, kept, source)
    add_link(owner_engine, solo, gone, source)
    with owner_engine.begin() as c:
        c.execute(text("delete from inbound_messages where id = :m"), {"m": gone})
    assert link_count(owner_engine, solo) == 1
    with owner_engine.connect() as c:
        left = c.execute(text("select message_id from customer_links")).scalars().all()
    assert kept in left
    assert gone not in left


def test_the_retention_purge_removes_the_link_with_the_mail(
    owner_engine: Engine,
    solo: UUID,
) -> None:
    """Deleting every message of a mailbox (as retention does) leaves no link behind."""
    source = add_source(owner_engine, solo)
    messages = [new_message(owner_engine, solo) for _ in range(3)]
    for m in messages:
        add_link(owner_engine, solo, m, source)
    with owner_engine.begin() as c:
        c.execute(text("delete from inbound_messages where tenant_id = :t"), {"t": solo})
    assert link_count(owner_engine, solo) == 0


def test_deleting_a_source_deletes_its_links_but_not_the_mail(
    owner_engine: Engine, solo: UUID
) -> None:
    source = add_source(owner_engine, solo)
    message = new_message(owner_engine, solo)
    add_link(owner_engine, solo, message, source)
    with owner_engine.begin() as c:
        c.execute(text("delete from customer_sources where id = :s"), {"s": source})
    assert link_count(owner_engine, solo) == 0
    with owner_engine.connect() as c:
        still = c.execute(
            text("select count(*) from inbound_messages where id = :m"), {"m": message}
        ).scalar_one()
    assert still == 1


def test_a_source_that_still_has_links_for_another_tenant_cannot_exist(
    owner_engine: Engine,
    pair: Pair,  # noqa: F811
) -> None:
    """Deleting A's source never touches B's link."""
    with owner_engine.begin() as c:
        c.execute(text("delete from customer_sources where id = :s"), {"s": pair.source_a})
    assert link_count(owner_engine, pair.a) == 0
    assert link_count(owner_engine, pair.b) == 1


def test_a_stored_mapping_holds_only_names_of_tables_and_columns(
    owner_engine: Engine, solo: UUID
) -> None:
    source = add_source(owner_engine, solo)
    with owner_engine.connect() as c:
        stored = c.execute(
            text("select mapping, secret_ref from customer_sources where id = :i"), {"i": source}
        ).one()
    assert stored.mapping == DEMO_MAPPING
    assert "password" not in stored.secret_ref.lower()
    assert "://" not in stored.secret_ref
    assert stored.secret_ref.startswith(("file:", "env:"))
