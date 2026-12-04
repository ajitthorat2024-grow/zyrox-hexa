"""Fixtures for the tenant-isolation tests."""

from collections.abc import Callable, Iterator
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from tests.integration.conftest import client, make_person  # noqa: F401 (fixtures)
from tests.integration.helpers import Person, csrf, sign_in_fully
from tests.isolation.harness import RESOURCE_KINDS, Tenancy


@pytest.fixture
def tenancy(
    client: TestClient,  # noqa: F811
    make_person: Callable[..., Person],  # noqa: F811
    owner_engine: Engine,
) -> Iterator[Tenancy]:
    """Two tenants; `client_a` is signed in as an admin of A, and every id belongs to B.

    Where a table exists for a kind of record, tenant B really owns one (so a leak would show).
    Kinds whose tables arrive in later milestones get a random id: the endpoints are still stubs
    that answer 501, which exposes nothing. When a milestone builds a table, add its row here.
    """
    person_a = make_person(role="admin")
    person_b = make_person(role="admin")
    secret_subject = f"b-secret-subject-{uuid4().hex[:10]}"
    account, message = uuid4(), uuid4()

    with owner_engine.begin() as c:
        user_b = c.execute(
            text("select id from users where email = :e"), {"e": person_b.email}
        ).scalar_one()
        c.execute(
            text(
                "insert into channel_accounts (id, tenant_id, type, address)"
                " values (:a, :t, 'rest', 'b-inbox@example.test')"
            ),
            {"a": account, "t": person_b.tenant_id},
        )
        c.execute(
            text(
                "insert into inbound_messages (id, tenant_id, channel_account_id, external_id,"
                " from_addr, subject, received_at, raw_ref, sha256, size_bytes, trace_id)"
                " values (:m, :t, :a, 'b1', 'sender@example.test', :s, now(), 'raw/b1', 'abc',"
                " 1, 'tr')"
            ),
            {"m": message, "t": person_b.tenant_id, "a": account, "s": secret_subject},
        )
        spam_id = c.execute(
            text(
                "insert into spam_verdicts (tenant_id, inbound_message_id, verdict, reason)"
                " values (:t, :m, 'spam', 'spam') returning id"
            ),
            {"t": person_b.tenant_id, "m": message},
        ).scalar_one()

    sign_in_fully(client, person_a)
    client.headers.update(csrf(client))  # so mutating calls reach the tenant check, not CSRF

    ids = {kind: str(uuid4()) for kind in RESOURCE_KINDS}
    ids.update(
        {
            "users": str(user_b),
            "messages": str(message),
            "channel-accounts": str(account),
            "spam": str(spam_id),
        }
    )
    yield Tenancy(
        client_a=client,
        ids_b=ids,
        b_values=frozenset({person_b.email, secret_subject, "b-inbox@example.test"}),
    )

    with owner_engine.begin() as c:
        for table in ("spam_verdicts", "inbound_messages", "channel_accounts"):
            c.execute(
                text(f"delete from {table} where tenant_id = :t"),  # noqa: S608
                {"t": person_b.tenant_id},
            )
