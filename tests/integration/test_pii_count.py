# ruff: noqa: F811  (pytest fixtures are imported and then requested by name)
"""RED-AUDIT PR d (ADR-0024, Ajit's answers Q5 and Q6, 2026-12-14): the count of hidden items.

Interface assumed (the coder must match, or tell QA):
- Migration 0022 adds `llm_calls.pii_redacted int not null default 0 check (>= 0)` and
  `llm_calls.pii_by_class jsonb not null default '{}'`.
- `DbTracer.record` writes `pii_redacted = sum(stat.pii.values())` and `pii_by_class = stat.pii`.
- `GET /api/v1/ai-ops` (admin only, as today) returns `pii_redacted_24h` (sum over this tenant's
  `llm_calls` of the last 24 hours) and `pii_by_class_24h` (class -> summed count). Counts only.
- A real classify run on a tainted personal mail writes llm_calls rows with `pii_redacted > 0`.
  Every attempt of one call, and every sampled run of the same mail, sees the same text, so the
  rows of one prompt carry the same count and a JSON retry does not add to it.
"""

import json
import os
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient
from prometheus_client import CollectorRegistry
from sqlalchemy import Engine, text
from sqlalchemy.exc import IntegrityError

from apps.api.main import app
from scripts.migrate_roundtrip import run_migrations, throwaway_database
from tests.integration.helpers import API, Person, sign_in_fully
from tests.integration.test_classify import (
    Admin,
    admin,  # noqa: F401  (fixture)
    api_uses_the_test_bucket,  # noqa: F401  (autouse fixture)
)
from tests.integration.test_migration_0019 import conninfo
from tests.integration.test_observability import traced  # noqa: F401  (fixture)
from tests.integration.test_pii_leaks import (
    COMPANY_IDS,
    KNOWN_VALUES,
    REASON_VALUES,
    Spy,
    personal_mail,
    run_personal,
    sweep,
)
from tests.pii_helpers import CROSS_SECTION, all_values, leaks
from zyrox.common.storage import ObjectStore
from zyrox.observability import CallRecord, CallStat, DbTracer

PII_CLASSES = {
    "email",
    "phone",
    "card",
    "aadhaar",
    "pan",
    "upi",
    "ifsc",
    "account",
    "name",
    "address",
}
_ = (COMPANY_IDS, CROSS_SECTION, Callable, Iterator)


def llm_rows(owner: Engine, tenant: UUID, prompt: str | None = None) -> list[Any]:
    sql = "select * from llm_calls where tenant_id = :t"
    if prompt:
        sql += " and prompt_id = :p"
    with owner.connect() as c:
        return list(c.execute(text(sql + " order by id"), {"t": tenant, "p": prompt}).all())


def insert_call(
    owner: Engine,
    tenant: UUID,
    *,
    when: datetime | None = None,
    pii: dict[str, int] | None = None,
    total: int | None = None,
) -> None:
    """A model-call row as an older worker or a newer one would have written it."""
    with owner.begin() as c:
        if pii is None:
            c.execute(
                text(
                    "insert into llm_calls (tenant_id, mailbox_type, prompt_id, prompt_version,"
                    " model, latency_ms, result, created_at) values (:t, 'company', 'classify',"
                    " 5, 'm', 50, 'ok', :w)"
                ),
                {"t": tenant, "w": when or datetime.now(UTC)},
            )
        else:
            c.execute(
                text(
                    "insert into llm_calls (tenant_id, mailbox_type, prompt_id, prompt_version,"
                    " model, latency_ms, result, created_at, pii_redacted, pii_by_class)"
                    " values (:t, 'company', 'classify', 5, 'm', 50, 'ok', :w, :n,"
                    " cast(:j as jsonb))"
                ),
                {
                    "t": tenant,
                    "w": when or datetime.now(UTC),
                    "n": total if total is not None else sum(pii.values()),
                    "j": json.dumps(pii),
                },
            )


# ---- 1. the migration --------------------------------------------------------------------------


def test_llm_calls_has_the_two_new_columns_with_safe_defaults(owner_engine: Engine) -> None:
    with owner_engine.connect() as c:
        cols = {
            r.column_name: r
            for r in c.execute(
                text(
                    "select column_name, data_type, is_nullable, column_default"
                    " from information_schema.columns where table_name = 'llm_calls'"
                )
            )
        }
    assert cols["pii_redacted"].data_type == "integer"
    assert cols["pii_redacted"].is_nullable == "NO"
    assert str(cols["pii_redacted"].column_default).strip("()") == "0"
    assert cols["pii_by_class"].data_type == "jsonb"
    assert cols["pii_by_class"].is_nullable == "NO"
    assert "{}" in str(cols["pii_by_class"].column_default)


def test_a_row_written_without_the_new_columns_reads_as_zero_and_empty(
    owner_engine: Engine, make_person: Callable[..., Person]
) -> None:
    tenant = make_person().tenant_id
    insert_call(owner_engine, tenant)  # the way an old worker wrote it
    (row,) = llm_rows(owner_engine, tenant)
    assert row.pii_redacted == 0 and row.pii_by_class == {}


def test_a_negative_count_is_refused(
    owner_engine: Engine, make_person: Callable[..., Person]
) -> None:
    tenant = make_person().tenant_id
    with pytest.raises(IntegrityError):
        insert_call(owner_engine, tenant, pii={"phone": 1}, total=-1)


def test_the_migration_applies_undoes_and_applies_again(owner_engine: Engine) -> None:
    def has(url: Any) -> set[str]:
        with psycopg.connect(conninfo(url)) as c:
            rows = c.execute(
                "select column_name from information_schema.columns where table_name = 'llm_calls'"
            ).fetchall()
        return {r[0] for r in rows}

    try:
        with throwaway_database(prefix="roundtrip") as url:
            run_migrations(url, ("up",))
            assert {"pii_redacted", "pii_by_class"} <= has(url)
            run_migrations(url, ("down", "up"))
            assert {"pii_redacted", "pii_by_class"} <= has(url)
    except psycopg.OperationalError as error:
        if os.environ.get("REQUIRE_DB"):
            raise
        pytest.skip(f"no superuser access to the local server: {type(error).__name__}")


# ---- 2. the tracer writes the counts ----------------------------------------------------------


def stat(**over: Any) -> CallStat:
    return CallStat("classify", 5, 40, 100, 9, "ok", None, 0, **over)


def test_the_db_tracer_stores_the_total_and_the_classes_of_a_call(
    app_engine: Engine, owner_engine: Engine, make_person: Callable[..., Person]
) -> None:
    tenant = make_person().tenant_id
    DbTracer(app_engine).record(
        CallRecord(tenant, "personal", "m", 3, stat(pii={"phone": 2, "email": 1, "pan": 1}))
    )
    (row,) = llm_rows(owner_engine, tenant)
    assert row.pii_redacted == 4
    assert row.pii_by_class == {"phone": 2, "email": 1, "pan": 1}


def test_a_clean_call_is_stored_as_zero_and_an_empty_object(
    app_engine: Engine, owner_engine: Engine, make_person: Callable[..., Person]
) -> None:
    tenant = make_person().tenant_id
    DbTracer(app_engine).record(CallRecord(tenant, "company", "m", None, stat()))
    (row,) = llm_rows(owner_engine, tenant)
    assert row.pii_redacted == 0 and row.pii_by_class == {}


# ---- 3a. a tainted mail through classify --------------------------------------------------------


def test_a_tainted_mail_leaves_a_count_with_the_right_classes_and_no_text(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    admin: Admin,
    traced: CollectorRegistry,
) -> None:
    person, account = admin
    personal_mail(app_engine, owner_engine, store, account)
    run_personal(app_engine, store, Spy())
    rows = llm_rows(owner_engine, person.tenant_id, "classify")
    assert rows, "classify must have written llm_calls rows"
    for r in rows:
        assert r.pii_redacted > 0
        assert r.pii_redacted == sum(r.pii_by_class.values())
        assert set(r.pii_by_class) <= PII_CLASSES
        assert all(isinstance(n, int) and n > 0 for n in r.pii_by_class.values())
    # The cross-section holds every structured class, so each must have been counted.
    seen = {k for r in rows for k in r.pii_by_class}
    assert {"email", "upi", "phone", "card", "aadhaar", "pan", "ifsc"} <= seen
    # Counts only: no raw value, in any column of any row.
    dump = sweep(owner_engine, person.tenant_id)["llm_calls"]
    assert dump
    assert leaks(dump, [*all_values(), *KNOWN_VALUES, *REASON_VALUES]) == []


def test_every_call_on_the_same_mail_reports_the_same_count(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    admin: Admin,
    traced: CollectorRegistry,
) -> None:
    person, account = admin
    personal_mail(app_engine, owner_engine, store, account)
    run_personal(app_engine, store, Spy())
    rows = llm_rows(owner_engine, person.tenant_id, "classify")
    assert len({(r.pii_redacted, json.dumps(r.pii_by_class, sort_keys=True)) for r in rows}) == 1


class FlakyOnce(Spy):
    """The first answer is not JSON, so the client retries inside one call."""

    def __init__(self) -> None:
        super().__init__()
        self.first = True

    def respond(self, messages: list[dict[str, str]], schema: dict[str, Any]) -> str:
        if self.first:
            self.first = False
            self.seen.append(messages)
            return "not json"
        return super().respond(messages, schema)


def test_a_json_retry_inside_a_call_does_not_double_the_count(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    admin: Admin,
    traced: CollectorRegistry,
) -> None:
    person, account = admin
    personal_mail(app_engine, owner_engine, store, account)
    run_personal(app_engine, store, FlakyOnce())
    rows = llm_rows(owner_engine, person.tenant_id, "classify")
    assert rows[0].retries == 1
    assert len({r.pii_redacted for r in rows}) == 1, "the retried call counted its items twice"


def test_a_clean_mail_leaves_a_zero_count(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    admin: Admin,
    traced: CollectorRegistry,
) -> None:
    from tests.integration.test_classify import PARCEL, PARCEL_ANSWER, feed_raw

    person, account = admin
    feed_raw(app_engine, store, account, PARCEL % uuid4().hex.encode())
    run_personal(app_engine, store, Spy(fixed=PARCEL_ANSWER))
    rows = llm_rows(owner_engine, person.tenant_id, "classify")
    assert rows and all(r.pii_redacted == 0 and r.pii_by_class == {} for r in rows)


# ---- 3b. the API ---------------------------------------------------------------------------------


def admin_client(person: Person) -> TestClient:
    web = TestClient(app)
    sign_in_fully(web, person)
    return web


def test_the_api_sums_the_last_24_hours_by_class_and_leaves_older_rows_out(
    owner_engine: Engine, make_person: Callable[..., Person]
) -> None:
    boss = make_person(role="admin")
    now = datetime.now(UTC)
    insert_call(
        owner_engine, boss.tenant_id, when=now - timedelta(hours=1), pii={"phone": 2, "email": 1}
    )
    insert_call(
        owner_engine, boss.tenant_id, when=now - timedelta(hours=23), pii={"phone": 1, "pan": 1}
    )
    insert_call(owner_engine, boss.tenant_id, when=now - timedelta(hours=25), pii={"phone": 50})
    insert_call(owner_engine, boss.tenant_id, when=now - timedelta(days=3), pii={"card": 9})
    insert_call(owner_engine, boss.tenant_id)  # an old-style row counts as nothing
    body = admin_client(boss).get(f"{API}/ai-ops").json()
    assert body["pii_redacted_24h"] == 5
    assert body["pii_by_class_24h"] == {"phone": 3, "email": 1, "pan": 1}
    assert body["classified_24h"] == 0 and len(body["recent_calls"]) == 5  # the rest still works


def test_a_tenant_never_sees_the_counts_of_another(
    owner_engine: Engine, make_person: Callable[..., Person]
) -> None:
    a, b = make_person(role="admin"), make_person(role="admin")
    insert_call(owner_engine, a.tenant_id, pii={"phone": 4, "upi": 2})
    insert_call(owner_engine, b.tenant_id, pii={"aadhaar": 1})
    seen_a = admin_client(a).get(f"{API}/ai-ops").json()
    seen_b = admin_client(b).get(f"{API}/ai-ops").json()
    assert (seen_a["pii_redacted_24h"], seen_a["pii_by_class_24h"]) == (6, {"phone": 4, "upi": 2})
    assert (seen_b["pii_redacted_24h"], seen_b["pii_by_class_24h"]) == (1, {"aadhaar": 1})


def test_a_tenant_with_no_calls_gets_zero_and_an_empty_object(
    make_person: Callable[..., Person],
) -> None:
    boss = make_person(role="admin")
    response = admin_client(boss).get(f"{API}/ai-ops")
    assert response.status_code == 200
    body = response.json()
    assert body["pii_redacted_24h"] == 0 and body["pii_by_class_24h"] == {}


def test_the_counts_follow_the_same_permission_as_the_rest_of_ai_health(
    make_person: Callable[..., Person],
) -> None:
    assert TestClient(app).get(f"{API}/ai-ops").status_code == 401
    agent = make_person(role="agent")
    assert admin_client(agent).get(f"{API}/ai-ops").status_code == 403


def test_the_api_answer_holds_numbers_and_class_names_only(
    owner_engine: Engine, make_person: Callable[..., Person]
) -> None:
    boss = make_person(role="admin")
    insert_call(owner_engine, boss.tenant_id, pii={"name": 3, "address": 1})
    body = admin_client(boss).get(f"{API}/ai-ops").json()
    assert set(body["pii_by_class_24h"]) <= PII_CLASSES
    assert all(isinstance(n, int) for n in body["pii_by_class_24h"].values())
