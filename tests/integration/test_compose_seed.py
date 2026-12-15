"""M5.2c: the `fresh_demo` option of the invented customer database (plan, "Demo data").

Interface assumed:
- `customer_db.create_demo_customers(admin_dsn, seed=SEED, fresh_demo=False)`; with `fresh_demo`
  true, after loading the world, each customer's latest non-rejected refund becomes `approved`
  with `expected_by` about now + 7 days. Rejected refunds and every amount stay as they were.
- It only ever writes to the `demo_customers` database; given a DSN for any other database it
  raises (`ValueError`, `RuntimeError` or `SystemExit`) and writes nothing.
- `scripts/seed_synthetic.py customers --fresh-demo` passes the flag.
Invented data only (the synthetic world, seed 4242).
"""

from collections import defaultdict
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

import psycopg
import pytest
from psycopg.conninfo import make_conninfo
from sqlalchemy import Engine, text
from sqlalchemy.engine import make_url

from scripts.seed_synthetic import main
from tests.integration.conftest import make_person  # noqa: F401 (fixture)
from tests.integration.customer_helpers import purge
from tests.integration.helpers import Person
from tests.integration.reclassify_helpers import rename_tenant
from tests.integration.test_customer_connector import admin_dsn, config
from tests.integration.test_demo_customers import read_secret
from zyrox.common.config import get_settings
from zyrox.compose.tables import Action, plan_refund_status
from zyrox.customer.connector import open_connector
from zyrox.customer.context import fetch_context
from zyrox.synthetic import customer_db
from zyrox.synthetic.world import build_world

SEED = 4242
WORLD = build_world(seed=SEED)
LIMIT = Decimal("25000")
ORDER_OF = {o.order_id: o for o in WORLD.orders}


def latest_non_rejected() -> dict[str, str]:
    """customer key -> refund id the seed must make `approved`."""
    by_customer: dict[str, list[Any]] = defaultdict(list)
    for r in WORLD.refunds:
        by_customer[ORDER_OF[r.order_id].customer_key].append(r)
    return {
        key: max((r for r in rs if r.status != "rejected"), key=lambda r: r.requested_at).refund_id
        for key, rs in by_customer.items()
        if any(r.status != "rejected" for r in rs)
    }


def refund_rows() -> dict[str, tuple[str, datetime, Decimal]]:
    with psycopg.connect(read_secret()) as db:
        found = db.execute(
            "select refund_id, status, expected_by, amount from retail.refunds"
        ).fetchall()
    return {r[0]: (r[1], r[2], r[3]) for r in found}


@pytest.fixture
def restore(owner_engine: Engine) -> Iterator[None]:
    """Leave the shared demo database as the plain world, whatever the test did."""
    try:
        customer_db.create_demo_customers(admin_dsn("postgres"), seed=SEED)
    except psycopg.OperationalError as error:
        pytest.skip(f"cannot create the demo database: {type(error).__name__}")
    yield
    customer_db.create_demo_customers(admin_dsn("postgres"), seed=SEED)


def fresh() -> None:
    customer_db.create_demo_customers(admin_dsn("postgres"), seed=SEED, fresh_demo=True)


# ---- fresh_demo=True ---------------------------------------------------------------------------


def test_each_customers_latest_non_rejected_refund_becomes_approved_about_a_week_out(
    restore: None,
) -> None:
    fresh()
    rows = refund_rows()
    now = datetime.now(UTC)
    targets = latest_non_rejected()
    assert len(targets) > 50
    for refund_id in targets.values():
        status, expected_by, _ = rows[refund_id]
        assert status == "approved"
        assert now + timedelta(days=6) < expected_by < now + timedelta(days=8)


def test_other_refunds_keep_their_world_status_and_date(restore: None) -> None:
    fresh()
    rows = refund_rows()
    changed = set(latest_non_rejected().values())
    for r in WORLD.refunds:
        if r.refund_id in changed:
            continue
        status, expected_by, _ = rows[r.refund_id]
        assert status == r.status
        assert expected_by == r.expected_by


def test_rejected_refunds_stay_rejected(restore: None) -> None:
    fresh()
    rows = refund_rows()
    rejected = [r for r in WORLD.refunds if r.status == "rejected"]
    assert rejected
    assert all(rows[r.refund_id][0] == "rejected" for r in rejected)


def test_no_amount_changes_so_refunds_over_the_limit_stay_over_the_limit(restore: None) -> None:
    fresh()
    rows = refund_rows()
    assert all(rows[r.refund_id][2] == r.amount for r in WORLD.refunds)
    over = [r for r in WORLD.refunds if r.currency == "INR" and r.amount > LIMIT]
    assert all(rows[r.refund_id][2] > LIMIT for r in over)


def test_row_counts_are_unchanged(restore: None) -> None:
    fresh()
    assert len(refund_rows()) == len(WORLD.refunds)


def test_running_it_again_gives_the_same_picture(restore: None) -> None:
    fresh()
    first = refund_rows()
    fresh()
    second = refund_rows()
    assert {k: v[0] for k, v in first.items()} == {k: v[0] for k, v in second.items()}
    assert all(abs(first[k][1] - second[k][1]) < timedelta(minutes=5) for k in first)


def test_the_decision_table_now_answers_for_a_customer_with_a_fresh_refund(restore: None) -> None:
    fresh()
    targets = latest_non_rejected()
    key = next(
        c.key
        for c in WORLD.customers
        if c.key in targets
        and max(
            (r for r in WORLD.refunds if ORDER_OF[r.order_id].customer_key == c.key),
            key=lambda r: r.requested_at,
        ).refund_id
        == targets[c.key]
    )
    customer = next(c for c in WORLD.customers if c.key == key)
    context = fetch_context(open_connector, config(), key, customer.email)
    plan = plan_refund_status(context, datetime.now(UTC))
    assert plan.action is Action.ANSWER
    assert plan.template == "refund_approved"


def test_without_the_flag_the_world_is_unchanged(restore: None) -> None:
    rows = refund_rows()
    for r in WORLD.refunds:
        assert rows[r.refund_id] == (r.status, r.expected_by, r.amount)


def test_the_flag_changes_something_the_plain_world_does_not(restore: None) -> None:
    before = refund_rows()
    fresh()
    assert refund_rows() != before


# ---- it never reaches another database -----------------------------------------------------------


def other_database_dsn() -> str:
    url = make_url(get_settings().migration_database_url.get_secret_value())
    return make_conninfo(admin_dsn("postgres"), dbname=url.database or "postgres")


def test_a_dsn_for_a_database_that_is_not_the_demo_one_is_refused_and_nothing_is_written(
    restore: None, owner_engine: Engine
) -> None:
    with pytest.raises((ValueError, RuntimeError, SystemExit)):
        customer_db.create_demo_customers(other_database_dsn(), seed=SEED, fresh_demo=True)
    with owner_engine.connect() as c:
        schemas = c.execute(
            text("select count(*) from information_schema.schemata where schema_name = 'retail'")
        ).scalar_one()
    assert schemas == 0


# ---- the command line ---------------------------------------------------------------------


@pytest.fixture
def tenant_name(
    make_person: Callable[..., Person],  # noqa: F811
    owner_engine: Engine,
) -> Iterator[str]:
    one = make_person(role="admin")
    try:
        yield rename_tenant(owner_engine, one.tenant_id)
    finally:
        purge(owner_engine, [one.tenant_id])


def seed(name: str, *extra: str) -> int:
    try:
        return main(["customers", "--tenant", name, "--seed", str(SEED), *extra])
    except psycopg.OperationalError as error:
        pytest.skip(f"cannot create the demo database: {type(error).__name__}")


def test_the_seed_command_with_fresh_demo_makes_refunds_approved(
    restore: None, tenant_name: str
) -> None:
    assert seed(tenant_name, "--fresh-demo") == 0
    rows = refund_rows()
    assert all(rows[i][0] == "approved" for i in latest_non_rejected().values())


def test_the_seed_command_without_the_flag_leaves_the_world_alone(
    restore: None, tenant_name: str
) -> None:
    assert seed(tenant_name) == 0
    rows = refund_rows()
    assert all(rows[r.refund_id] == (r.status, r.expected_by, r.amount) for r in WORLD.refunds)


# ---- `--fresh-demo` also re-verifies the customer source ----------------------------------


@pytest.fixture
def two_tenants(
    make_person: Callable[..., Person],  # noqa: F811
    owner_engine: Engine,
) -> Iterator[tuple[UUID, str, UUID]]:
    one, two = make_person(role="admin"), make_person(role="admin")
    try:
        yield one.tenant_id, rename_tenant(owner_engine, one.tenant_id), two.tenant_id
    finally:
        purge(owner_engine, [one.tenant_id, two.tenant_id])


def source_rows(owner: Engine, tenant: UUID) -> list[dict[str, Any]]:
    with owner.connect() as c:
        return [
            dict(r._mapping)
            for r in c.execute(
                text("select * from customer_sources where tenant_id = :t order by created_at"),
                {"t": tenant},
            )
        ]


def test_after_fresh_demo_the_source_is_active_and_verified_read_only(
    restore: None, owner_engine: Engine, two_tenants: tuple[UUID, str, UUID]
) -> None:
    tenant, name, _ = two_tenants
    assert seed(name, "--fresh-demo") == 0
    (row,) = source_rows(owner_engine, tenant)
    assert row["status"] == "active"
    assert row["readonly_verified_at"] is not None
    assert row["customer_count"] > 0
    assert row["last_sync_at"] is not None


def test_fresh_demo_prints_the_source_state_without_secrets(
    restore: None,
    two_tenants: tuple[UUID, str, UUID],
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    _, name, _ = two_tenants
    assert seed(name, "--fresh-demo") == 0
    out = capsys.readouterr()
    shown = out.out + out.err + caplog.text
    assert "customer source: active" in shown
    for forbidden in ("password", "postgresql://", "postgres://", "demo_reader@", "host="):
        assert forbidden not in shown.lower()
    assert read_secret() not in shown


def test_fresh_demo_twice_keeps_one_active_source(
    restore: None, owner_engine: Engine, two_tenants: tuple[UUID, str, UUID]
) -> None:
    tenant, name, _ = two_tenants
    assert seed(name, "--fresh-demo") == 0
    (first,) = source_rows(owner_engine, tenant)
    assert seed(name, "--fresh-demo") == 0
    (second,) = source_rows(owner_engine, tenant)
    assert second["id"] == first["id"]
    assert second["status"] == "active"


def test_without_the_flag_the_source_status_is_not_changed(
    restore: None, owner_engine: Engine, two_tenants: tuple[UUID, str, UUID]
) -> None:
    tenant, name, _ = two_tenants
    assert seed(name) == 0
    (row,) = source_rows(owner_engine, tenant)
    assert row["status"] == "pending"
    assert row["readonly_verified_at"] is None
    assert seed(name) == 0
    assert source_rows(owner_engine, tenant)[0]["status"] == "pending"


def test_a_wrong_reader_secret_makes_the_source_failed_and_the_command_exit_one(
    restore: None,
    owner_engine: Engine,
    two_tenants: tuple[UUID, str, UUID],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    tenant, name, _ = two_tenants
    monkeypatch.setattr(customer_db, "reader_dsn_reference", lambda: "file:no-such-reader-zz9")
    assert seed(name, "--fresh-demo") == 1
    (row,) = source_rows(owner_engine, tenant)
    assert row["status"] == "failed"
    assert row["readonly_verified_at"] is None
    out = capsys.readouterr()
    assert "customer source: failed" in out.out + out.err
    for forbidden in ("password", "postgresql://", "postgres://", "host="):
        assert forbidden not in (out.out + out.err).lower()


def test_a_failed_source_is_made_active_again_by_a_good_run(
    restore: None,
    owner_engine: Engine,
    two_tenants: tuple[UUID, str, UUID],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant, name, _ = two_tenants
    with monkeypatch.context() as bad:
        bad.setattr(customer_db, "reader_dsn_reference", lambda: "file:no-such-reader-zz9")
        assert seed(name, "--fresh-demo") == 1
    assert source_rows(owner_engine, tenant)[0]["status"] == "failed"
    assert seed(name, "--fresh-demo") == 0
    (row,) = source_rows(owner_engine, tenant)
    assert row["status"] == "active"
    assert row["readonly_verified_at"] is not None


def test_fresh_demo_never_touches_another_tenants_sources(
    restore: None, owner_engine: Engine, two_tenants: tuple[UUID, str, UUID]
) -> None:
    from tests.integration.customer_helpers import add_source

    _, name, other = two_tenants
    add_source(owner_engine, other, status="pending", name="Other tenant system")
    before = source_rows(owner_engine, other)
    with owner_engine.connect() as c:
        audits_before = c.execute(
            text("select count(*) from audit_events where tenant_id = :t"), {"t": other}
        ).scalar_one()
    assert seed(name, "--fresh-demo") == 0
    assert source_rows(owner_engine, other) == before
    with owner_engine.connect() as c:
        audits_after = c.execute(
            text("select count(*) from audit_events where tenant_id = :t"), {"t": other}
        ).scalar_one()
    assert audits_after == audits_before


def test_the_command_unknown_tenant_still_fails_with_the_flag(
    restore: None, capsys: pytest.CaptureFixture[str]
) -> None:
    assert seed("No Such Tenant Anywhere", "--fresh-demo") == 1
    assert "No such tenant." in capsys.readouterr().err
    rows = refund_rows()
    assert all(rows[r.refund_id][0] == r.status for r in WORLD.refunds)
