"""email_embeddings and fast_models are tenant-isolated (M4.4a)."""

import json
import random
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from uuid import UUID

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError

from tests.integration.conftest import make_person  # noqa: F401 (fixture)
from tests.integration.fast_helpers import (
    add_account,
    add_embedding,
    add_message,
    cluster_vector,
    literal,
)
from tests.integration.helpers import Person
from zyrox.common.db import tenant_session

TABLES = ("email_embeddings", "fast_models")


@dataclass(frozen=True)
class Pair:
    a: UUID
    b: UUID
    message_a: UUID
    message_b: UUID


def add_model(owner: Engine, tenant: UUID) -> None:
    with owner.begin() as c:
        c.execute(
            text(
                "insert into fast_models (tenant_id, mailbox_type, version, trained_on, accuracy,"
                " threshold, active, topics, model) values (:t, 'company', 1, 50, 0.97, 0.9,"
                " true, cast(:j as jsonb), cast(:j as jsonb))"
            ),
            {"t": tenant, "j": json.dumps({"topics": ["X", "Y"]})},
        )


@pytest.fixture
def pair(make_person: Callable[..., Person], owner_engine: Engine) -> Iterator[Pair]:  # noqa: F811
    one, two = make_person(role="admin"), make_person(role="admin")
    rng = random.Random(3)  # noqa: S311
    ids: list[UUID] = []
    try:
        for person in (one, two):
            message = add_message(
                owner_engine, person.tenant_id, add_account(owner_engine, person.tenant_id)
            )
            ids.append(message)
            add_embedding(owner_engine, person.tenant_id, message, cluster_vector(0, rng))
            add_model(owner_engine, person.tenant_id)
        yield Pair(one.tenant_id, two.tenant_id, ids[0], ids[1])
    finally:
        with owner_engine.begin() as c:
            for tenant in (one.tenant_id, two.tenant_id):
                for table in ("fast_models", "inbound_messages", "channel_accounts"):
                    try:
                        with c.begin_nested():
                            c.execute(
                                text(f"delete from {table} where tenant_id = :t"),  # noqa: S608
                                {"t": tenant},
                            )
                    except Exception:  # noqa: S110  (table missing before the migration exists)
                        pass


@pytest.mark.parametrize("table", TABLES)
def test_a_tenant_sees_only_its_own_rows(app_engine: Engine, pair: Pair, table: str) -> None:
    with tenant_session(app_engine, pair.a) as s:
        own = s.execute(text(f"select count(*) from {table}")).scalar_one()  # noqa: S608
        other = s.execute(
            text(f"select count(*) from {table} where tenant_id = :b"),  # noqa: S608
            {"b": pair.b},
        ).scalar_one()
    assert (own, other) == (1, 0)


@pytest.mark.parametrize("table", TABLES)
def test_no_tenant_set_means_no_rows(app_engine: Engine, pair: Pair, table: str) -> None:
    with app_engine.connect() as c:
        assert c.execute(text(f"select count(*) from {table}")).scalar_one() == 0  # noqa: S608


def test_a_tenant_cannot_store_an_embedding_for_another_tenant(
    app_engine: Engine, pair: Pair
) -> None:
    with (
        pytest.raises(DBAPIError, match="row-level security"),
        tenant_session(app_engine, pair.a) as s,
    ):
        s.execute(
            text(
                "insert into email_embeddings (message_id, tenant_id, model, embedding)"
                " values (:m, :t, 'bge-m3', cast(:v as vector))"
            ),
            {"m": pair.message_b, "t": pair.b, "v": literal(cluster_vector(1, random.Random(1)))},  # noqa: S311
        )


def test_a_tenant_cannot_store_a_model_for_another_tenant(app_engine: Engine, pair: Pair) -> None:
    with (
        pytest.raises(DBAPIError, match="row-level security"),
        tenant_session(app_engine, pair.a) as s,
    ):
        s.execute(
            text(
                "insert into fast_models (tenant_id, mailbox_type, version, trained_on, accuracy,"
                " threshold, active, topics, model) values (:t, 'company', 9, 50, 0.97, 0.9,"
                " true, '[]'::jsonb, '{}'::jsonb)"
            ),
            {"t": pair.b},
        )


@pytest.mark.parametrize(
    ("table", "change"),
    [
        ("email_embeddings", "update email_embeddings set model = 'x' where tenant_id = :b"),
        ("email_embeddings", "delete from email_embeddings where tenant_id = :b"),
        ("fast_models", "update fast_models set active = false where tenant_id = :b"),
        ("fast_models", "delete from fast_models where tenant_id = :b"),
    ],
)
def test_a_tenant_cannot_change_or_delete_another_tenants_rows(
    app_engine: Engine, owner_engine: Engine, pair: Pair, table: str, change: str
) -> None:
    with tenant_session(app_engine, pair.a) as s:
        assert s.execute(text(change), {"b": pair.b}).rowcount == 0  # type: ignore[attr-defined]
    with owner_engine.connect() as c:
        left = c.execute(
            text(f"select count(*) from {table} where tenant_id = :b"),  # noqa: S608
            {"b": pair.b},
        ).scalar_one()
    assert left == 1
