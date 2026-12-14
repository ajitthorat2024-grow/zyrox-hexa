"""M5.1: migration 0023 (`policies`), seeding, versioning and the `compose.decided` audit row."""

import json
from collections.abc import Callable, Iterator
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError, IntegrityError

from tests.integration.conftest import make_person  # noqa: F401 (fixture)
from tests.integration.helpers import Person
from zyrox.common.audit import record_system_event
from zyrox.common.db import tenant_session
from zyrox.policy.loader import PolicyDecision
from zyrox.policy.store import ensure_policy, record_decision

COLUMNS = {"id", "tenant_id", "version", "doc", "active", "created_by", "created_at"}


@pytest.fixture
def tenant(make_person: Callable[..., Person], owner_engine: Engine) -> Iterator[UUID]:  # noqa: F811
    person = make_person(role="admin")
    try:
        yield person.tenant_id
    finally:
        with owner_engine.begin() as c:
            c.execute(text("delete from policies where tenant_id = :t"), {"t": person.tenant_id})
            c.execute(
                text("delete from audit_events where tenant_id = :t"), {"t": person.tenant_id}
            )


def rows(owner: Engine, tenant: UUID) -> list[tuple[int, bool, object]]:
    with owner.connect() as c:
        return [
            tuple(r)
            for r in c.execute(
                text(
                    "select version, active, created_by from policies where tenant_id = :t"
                    " order by version"
                ),
                {"t": tenant},
            )
        ]


def test_the_policies_table_has_the_documented_columns(owner_engine: Engine) -> None:
    with owner_engine.connect() as c:
        found = {
            r[0]
            for r in c.execute(
                text(
                    "select column_name from information_schema.columns"
                    " where table_schema = 'public' and table_name = 'policies'"
                )
            )
        }
    assert found == COLUMNS


def test_row_level_security_is_on_for_policies(owner_engine: Engine) -> None:
    with owner_engine.connect() as c:
        enabled = c.execute(
            text("select relrowsecurity from pg_class where relname = 'policies'")
        ).scalar_one()
        n = c.execute(
            text("select count(*) from pg_policies where tablename = 'policies'")
        ).scalar_one()
    assert enabled is True
    assert n >= 1


def test_the_first_use_seeds_version_one_from_the_file(
    app_engine: Engine, owner_engine: Engine, tenant: UUID
) -> None:
    with tenant_session(app_engine, tenant) as s:
        version, doc = ensure_policy(s)
    assert version == 1
    assert doc.topics["Refunds"].max_amount == Decimal("25000")
    assert doc.currency == "INR"
    assert rows(owner_engine, tenant) == [(1, True, None)]


def test_seeding_twice_leaves_one_row(
    app_engine: Engine, owner_engine: Engine, tenant: UUID
) -> None:
    for _ in range(3):
        with tenant_session(app_engine, tenant) as s:
            version, _doc = ensure_policy(s)
        assert version == 1
    assert rows(owner_engine, tenant) == [(1, True, None)]


def test_a_new_version_is_a_new_row_and_the_old_row_is_untouched(
    app_engine: Engine, owner_engine: Engine, tenant: UUID
) -> None:
    with tenant_session(app_engine, tenant) as s:
        _v, doc = ensure_policy(s)
    changed = json.loads(doc.model_dump_json())
    changed["version"] = 2
    changed["topics"]["Refunds"]["max_amount"] = "10000"
    with owner_engine.begin() as c:  # a value changes by SQL in this scope (ADR-0025 point 2)
        before = c.execute(
            text("select doc from policies where tenant_id = :t and version = 1"), {"t": tenant}
        ).scalar_one()
        c.execute(text("update policies set active = false where tenant_id = :t"), {"t": tenant})
        c.execute(
            text(
                "insert into policies (tenant_id, version, doc, active)"
                " values (:t, 2, cast(:d as jsonb), true)"
            ),
            {"t": tenant, "d": json.dumps(changed)},
        )
        after = c.execute(
            text("select doc from policies where tenant_id = :t and version = 1"), {"t": tenant}
        ).scalar_one()
    assert before == after
    with tenant_session(app_engine, tenant) as s:
        version, newest = ensure_policy(s)
    assert version == 2
    assert newest.topics["Refunds"].max_amount == Decimal("10000")
    assert [r[0] for r in rows(owner_engine, tenant)] == [1, 2]


def test_ensure_policy_never_updates_an_existing_version(
    app_engine: Engine, owner_engine: Engine, tenant: UUID
) -> None:
    with tenant_session(app_engine, tenant) as s:
        ensure_policy(s)
    with owner_engine.begin() as c:
        c.execute(
            text(
                "update policies set doc = jsonb_set(doc, '{currency}', '\"USD\"')"
                " where tenant_id = :t"
            ),
            {"t": tenant},
        )
    with tenant_session(app_engine, tenant) as s:
        version, doc = ensure_policy(s)
    assert version == 1
    assert doc.currency == "USD"  # the stored row wins; the file never overwrites it


def test_a_version_number_is_unique_within_a_tenant(owner_engine: Engine, tenant: UUID) -> None:
    sql = text(
        "insert into policies (tenant_id, version, doc, active) values (:t, 1, '{}'::jsonb, false)"
    )
    with owner_engine.begin() as c:
        c.execute(sql, {"t": tenant})
    with pytest.raises(IntegrityError), owner_engine.begin() as c:
        c.execute(sql, {"t": tenant})


def test_only_one_version_per_tenant_may_be_active(owner_engine: Engine, tenant: UUID) -> None:
    with owner_engine.begin() as c:
        c.execute(
            text(
                "insert into policies (tenant_id, version, doc, active)"
                " values (:t, 1, '{}'::jsonb, true)"
            ),
            {"t": tenant},
        )
    with pytest.raises(IntegrityError), owner_engine.begin() as c:
        c.execute(
            text(
                "insert into policies (tenant_id, version, doc, active)"
                " values (:t, 2, '{}'::jsonb, true)"
            ),
            {"t": tenant},
        )


@pytest.mark.parametrize(
    "change",
    [
        "update policies set doc = '{}'::jsonb where tenant_id = :t",
        "update policies set version = 9 where tenant_id = :t",
        "delete from policies where tenant_id = :t",
    ],
)
def test_the_app_can_only_insert_and_read_policies_never_change_them(
    app_engine: Engine, owner_engine: Engine, tenant: UUID, change: str
) -> None:
    with tenant_session(app_engine, tenant) as s:
        ensure_policy(s)
    with (
        pytest.raises(DBAPIError, match="permission denied"),
        tenant_session(app_engine, tenant) as s,
    ):
        s.execute(text(change), {"t": tenant})
    assert rows(owner_engine, tenant) == [(1, True, None)]


def audit_rows(owner: Engine, tenant: UUID, action: str) -> list[dict[str, object]]:
    with owner.connect() as c:
        return [
            dict(r._mapping)
            for r in c.execute(
                text(
                    "select action, result, actor_kind, trace_id, subject_id, detail"
                    " from audit_events where tenant_id = :t and action = :a"
                ),
                {"t": tenant, "a": action},
            )
        ]


def test_the_system_audit_helper_stores_the_trace_id(
    app_engine: Engine, owner_engine: Engine, tenant: UUID
) -> None:
    with tenant_session(app_engine, tenant) as s:
        record_system_event(
            s,
            tenant,
            "compose.decided",
            "ok",
            "inbound_message",
            str(uuid4()),
            {"policy_version": 1},
            trace_id="trace-m51-a",
        )
    [row] = audit_rows(owner_engine, tenant, "compose.decided")
    assert row["trace_id"] == "trace-m51-a"
    assert row["actor_kind"] == "system"


def test_the_system_audit_helper_still_works_without_a_trace_id(
    app_engine: Engine, owner_engine: Engine, tenant: UUID
) -> None:
    with tenant_session(app_engine, tenant) as s:
        record_system_event(s, tenant, "compose.decided", "ok", "inbound_message", "x")
    [row] = audit_rows(owner_engine, tenant, "compose.decided")
    assert row["trace_id"] is None


def test_a_decision_writes_a_compose_decided_event_with_the_policy_version(
    app_engine: Engine, owner_engine: Engine, tenant: UUID
) -> None:
    message = uuid4()
    decision = PolicyDecision(
        mode="person",
        reason_code="amount_over_limit",
        reason_text="The refund is above the limit.",
        policy_version=4,
    )
    with tenant_session(app_engine, tenant) as s:
        record_decision(
            s,
            tenant,
            message,
            decision,
            trace_id="trace-m51-b",
            intent="REFUND_STATUS",
            confidence=0.93,
        )
    [row] = audit_rows(owner_engine, tenant, "compose.decided")
    detail = row["detail"]
    assert isinstance(detail, dict)
    assert detail["policy_version"] == 4
    assert detail["mode"] == "person"
    assert detail["reason_code"] == "amount_over_limit"
    assert row["trace_id"] == "trace-m51-b"
    assert row["subject_id"] == str(message)


def test_the_audit_event_holds_no_customer_values(
    app_engine: Engine, owner_engine: Engine, tenant: UUID
) -> None:
    decision = PolicyDecision(
        mode="draft", reason_code="ok", reason_text="Within the rules.", policy_version=1
    )
    with tenant_session(app_engine, tenant) as s:
        record_decision(
            s,
            tenant,
            uuid4(),
            decision,
            trace_id="trace-m51-c",
            intent="REFUND_STATUS",
            confidence=0.9,
        )
    [row] = audit_rows(owner_engine, tenant, "compose.decided")
    blob = json.dumps(row["detail"]).lower()
    for forbidden in ("@", "inr", "₹", "amount", "name", "email", "subject", "body"):
        assert forbidden not in blob
