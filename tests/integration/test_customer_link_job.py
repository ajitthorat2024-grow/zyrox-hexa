# ruff: noqa: F811  (pytest fixtures are imported and then requested by name)
"""M4.5b: the `customer_link` job (ADR-0023, Developer Guide 9.8) on the real database.

Interface assumed (the coder must match, or tell QA):
- Job kind `"customer_link"`, payload `{"message_id": "<uuid>"}` only, dedupe key = message id.
- `zyrox.customer.service.make_handler(engine, store, *, opener=open_connector, cache=None)`
  returns a `zyrox.queue.Handler`. `opener(SourceConfig)` returns a `CustomerConnector`; `cache` is
  a `TtlCache` (default: one shared per process). The handler reads the sender (`from_addr`), the
  body (text in the object store), the classification entities and the tenant's `active` source;
  it writes one `customer_links` row and one `customer.linked` audit event (ids and method only).
- A customer-system failure (OperationalError, SecretUnavailable, timeout) is raised so the job
  retries (a DeferredError after the last normal attempt, like classify); never stored as `none`.
- A message that no longer exists is a `PermanentError` (the job goes `dead`, nothing written).
"""

import logging
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import psycopg
import pytest
from psycopg.conninfo import make_conninfo
from sqlalchemy import Engine, text

from tests.fakes.customer import FakeCustomerSystem, a_small_world, private_values
from tests.integration.customer_helpers import add_source, purge
from tests.integration.customer_job_helpers import (
    KIND,
    active_admin,  # noqa: F401  (fixture)
    enqueue_link,
    handler_for,
    link_jobs,
    links,
    mail,
    new_mail,
)
from tests.integration.test_classify import (
    PARCEL,
    Admin,
    admin,  # noqa: F401  (fixture)
    api_uses_the_test_bucket,  # noqa: F401  (autouse fixture)
    classify_all,
    feed_raw,
)
from tests.integration.test_classify_defer import claim_mine
from zyrox.common.config import get_settings
from zyrox.common.secrets import store_secret
from zyrox.common.storage import ObjectStore
from zyrox.customer.cache import TtlCache
from zyrox.llm import get_client
from zyrox.queue import process

ASHA = "asha.rao@mail-1.example"
ORDER = [{"type": "order_id", "value": "ZR-2026-009001"}]
Active = tuple[Admin, UUID]


def run_job(
    app_engine: Engine,
    owner: Engine,
    store: ObjectStore,
    admin: Admin,
    message: UUID,
    system: FakeCustomerSystem | None = None,
    cache: TtlCache | None = None,
) -> str | None:
    person, _ = admin
    enqueue_link(owner, person.tenant_id, message)
    job = claim_mine(owner, person.tenant_id, KIND)
    return process(app_engine, job, {KIND: handler_for(app_engine, store, system, cache)})


def down_system(error: Exception) -> FakeCustomerSystem:
    system = a_small_world()
    system.error = error
    return system


# ---- one link row, ids and method only ----------------------------------------------------


def test_a_known_sender_gets_a_verified_email_link_with_ids_only(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, active_admin: Active
) -> None:
    admin, source = active_admin
    person, account = admin
    message = new_mail(app_engine, owner_engine, store, account, ASHA)
    assert run_job(app_engine, owner_engine, store, admin, message, a_small_world()) == "done"
    (row,) = links(owner_engine, person.tenant_id)
    assert (row.message_id, row.customer_source_id) == (message, source)
    assert (row.customer_ref, row.match_method, row.owner_verified) == ("C90001", "email", True)


def test_the_link_table_holds_nothing_but_ids_and_the_method(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, active_admin: Active
) -> None:
    admin, _ = active_admin
    person, account = admin
    system = a_small_world()
    message = new_mail(app_engine, owner_engine, store, account, ASHA, "call 98765 40001")
    run_job(app_engine, owner_engine, store, admin, message, system)
    (row,) = links(owner_engine, person.tenant_id)
    assert set(row._fields) == {
        "message_id",
        "tenant_id",
        "customer_source_id",
        "customer_ref",
        "match_method",
        "owner_verified",
        "created_at",
    }
    blob = " ".join(str(v) for v in row)
    for value in private_values(system):
        assert str(value) not in blob


def test_an_unknown_sender_is_stored_as_no_match_once_and_not_looked_up_again(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, active_admin: Active
) -> None:
    admin, _ = active_admin
    person, account = admin
    system = a_small_world()
    message = new_mail(app_engine, owner_engine, store, account, "nobody@mail-9.example")
    run_job(app_engine, owner_engine, store, admin, message, system)
    (row,) = links(owner_engine, person.tenant_id)
    assert (row.customer_ref, row.match_method, row.owner_verified) == (None, "none", False)
    asked = len(system.calls)
    assert asked > 0
    assert run_job(app_engine, owner_engine, store, admin, message, system) == "done"
    assert len(system.calls) == asked  # not re-checked
    assert [r.match_method for r in links(owner_engine, person.tenant_id)] == ["none"]


def test_two_customers_with_the_sender_email_are_stored_as_no_match(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, active_admin: Active
) -> None:
    admin, _ = active_admin
    person, account = admin
    message = new_mail(app_engine, owner_engine, store, account, "shared@mail-3.example")
    run_job(app_engine, owner_engine, store, admin, message, a_small_world())
    (row,) = links(owner_engine, person.tenant_id)
    assert (row.customer_ref, row.match_method, row.owner_verified) == (None, "none", False)


def test_a_quoted_order_id_from_an_unknown_sender_is_a_possible_match_not_verified(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, active_admin: Active
) -> None:
    admin, _ = active_admin
    person, account = admin
    message = new_mail(
        app_engine, owner_engine, store, account, "stranger@mail-9.example", entities=ORDER
    )
    run_job(app_engine, owner_engine, store, admin, message, a_small_world())
    (row,) = links(owner_engine, person.tenant_id)
    assert (row.customer_ref, row.match_method, row.owner_verified) == ("C90001", "order_id", False)


def test_a_phone_in_the_mail_gives_an_unverified_phone_link_and_is_not_saved_anywhere(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, active_admin: Active
) -> None:
    admin, _ = active_admin
    person, account = admin
    message = new_mail(
        app_engine,
        owner_engine,
        store,
        account,
        "stranger@mail-9.example",
        "Please call me on +91 98765 40002 about my refund.",
    )
    run_job(app_engine, owner_engine, store, admin, message, a_small_world())
    (row,) = links(owner_engine, person.tenant_id)
    assert (row.customer_ref, row.match_method, row.owner_verified) == ("C90002", "phone", False)
    with owner_engine.connect() as c:
        stored = c.execute(
            text(
                "select coalesce((select string_agg(entities::text, ' ') from classifications"
                " where tenant_id = :t), '') || ' ' || coalesce((select string_agg(payload::text,"
                " ' ') from jobs where tenant_id = :t), '') || ' ' || coalesce((select"
                " string_agg(detail::text, ' ') from audit_events where tenant_id = :t), '')"
            ),
            {"t": person.tenant_id},
        ).scalar_one()
    assert "9876540002" not in stored.replace(" ", "")


def test_a_phone_in_a_real_classified_mail_never_reaches_the_stored_entities(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, active_admin: Active
) -> None:
    admin, _ = active_admin
    person, account = admin
    data = mail("stranger@mail-9.example", "My order 88231 is late. Call +91 98765 40002 please.")
    feed_raw(app_engine, store, account, data)
    classify_all(app_engine, store, get_client())
    with owner_engine.connect() as c:
        entities = c.execute(
            text("select entities::text from classifications where tenant_id = :t"),
            {"t": person.tenant_id},
        ).scalar_one()
    assert "98765" not in entities.replace(" ", "")
    assert "phone" not in entities


# ---- idempotence and the queue ------------------------------------------------------------


def test_running_the_job_twice_leaves_one_link_and_one_audit_event(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, active_admin: Active
) -> None:
    admin, _ = active_admin
    person, account = admin
    message = new_mail(app_engine, owner_engine, store, account, ASHA)
    system = a_small_world()
    run_job(app_engine, owner_engine, store, admin, message, system)
    run_job(app_engine, owner_engine, store, admin, message, system)
    assert len(links(owner_engine, person.tenant_id)) == 1
    with owner_engine.connect() as c:
        events = c.execute(
            text(
                "select count(*) from audit_events where tenant_id = :t"
                " and action = 'customer.linked'"
            ),
            {"t": person.tenant_id},
        ).scalar_one()
    assert events == 1


def test_queueing_the_job_twice_for_one_message_leaves_one_job(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, active_admin: Active
) -> None:
    admin, _ = active_admin
    person, account = admin
    message = new_mail(app_engine, owner_engine, store, account, ASHA)
    enqueue_link(owner_engine, person.tenant_id, message)
    enqueue_link(owner_engine, person.tenant_id, message)
    assert len(link_jobs(owner_engine, person.tenant_id)) == 1


def test_a_message_that_is_gone_is_a_permanent_no_op(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, active_admin: Active
) -> None:
    admin, _ = active_admin
    person, _ = admin
    system = a_small_world()
    assert run_job(app_engine, owner_engine, store, admin, uuid4(), system) == "dead"
    assert links(owner_engine, person.tenant_id) == []
    assert system.calls == []


def test_a_tenant_without_an_active_source_writes_nothing(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    admin: Admin,
) -> None:
    person, account = admin
    for status in ("pending", "failed"):
        add_source(owner_engine, person.tenant_id, status=status, name=f"System {status}")
    message = new_mail(app_engine, owner_engine, store, account, ASHA)
    system = a_small_world()
    try:
        assert run_job(app_engine, owner_engine, store, admin, message, system) == "done"
        assert links(owner_engine, person.tenant_id) == []
        assert system.calls == []
    finally:
        purge(owner_engine, [person.tenant_id])


def test_the_audit_event_has_ids_and_method_only(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, active_admin: Active
) -> None:
    admin, _ = active_admin
    person, account = admin
    system = a_small_world()
    message = new_mail(app_engine, owner_engine, store, account, ASHA, "call 98765 40001")
    run_job(app_engine, owner_engine, store, admin, message, system)
    with owner_engine.connect() as c:
        (event,) = c.execute(
            text("select * from audit_events where tenant_id = :t and action = 'customer.linked'"),
            {"t": person.tenant_id},
        ).all()
    blob = str(tuple(event))
    assert str(message) in blob
    assert "email" in blob  # the method
    for value in private_values(system):
        assert str(value) not in blob


# ---- the customer system is down ----------------------------------------------------------


@pytest.mark.parametrize(
    "error",
    [psycopg.OperationalError("connection refused"), TimeoutError("statement timeout")],
)
def test_a_customer_system_that_is_down_retries_and_stores_nothing(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    active_admin: Active,
    error: Exception,
) -> None:
    admin, _ = active_admin
    person, account = admin
    message = new_mail(app_engine, owner_engine, store, account, ASHA)
    system = down_system(error)
    for _ in range(5):
        assert run_job(app_engine, owner_engine, store, admin, message, system) == "pending"
        (job,) = link_jobs(owner_engine, person.tenant_id)
        assert job.status == "pending"
        assert links(owner_engine, person.tenant_id) == []
    assert job.last_error == type(error).__name__


def test_a_parked_job_never_dies_while_the_customer_system_stays_down(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, active_admin: Active
) -> None:
    admin, _ = active_admin
    person, account = admin
    message = new_mail(app_engine, owner_engine, store, account, ASHA)
    system = down_system(psycopg.OperationalError("connection refused"))
    for _ in range(8):
        assert run_job(app_engine, owner_engine, store, admin, message, system) == "pending"
    assert [j.status for j in link_jobs(owner_engine, person.tenant_id)] == ["pending"]
    assert links(owner_engine, person.tenant_id) == []


def test_after_the_customer_system_recovers_the_job_links_normally(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, active_admin: Active
) -> None:
    admin, _ = active_admin
    person, account = admin
    message = new_mail(app_engine, owner_engine, store, account, ASHA)
    system = down_system(psycopg.OperationalError("connection refused"))
    run_job(app_engine, owner_engine, store, admin, message, system)
    system.error = None
    job = claim_mine(owner_engine, person.tenant_id, KIND)
    handler = handler_for(app_engine, store, system)
    assert process(app_engine, job, {KIND: handler}) == "done"
    (row,) = links(owner_engine, person.tenant_id)
    assert row.match_method == "email"


def test_a_source_whose_secret_is_missing_retries_and_stores_nothing(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    admin: Admin,
) -> None:
    person, account = admin
    add_source(
        owner_engine, person.tenant_id, status="active", secret_ref=f"file:none-{uuid4().hex[:8]}"
    )
    try:
        message = new_mail(app_engine, owner_engine, store, account, ASHA)
        assert run_job(app_engine, owner_engine, store, admin, message) == "pending"
        assert links(owner_engine, person.tenant_id) == []
        (job,) = link_jobs(owner_engine, person.tenant_id)
        assert (job.status, job.last_error) == ("pending", "SecretUnavailable")
    finally:
        purge(owner_engine, [person.tenant_id])


def test_a_customer_system_that_refuses_connections_retries_through_the_real_connector(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    admin: Admin,
) -> None:
    person, account = admin
    name = f"qa-closed-{uuid4().hex[:8]}"
    ref = store_secret(
        name,
        make_conninfo(host="127.0.0.1", port=1, user="nobody", password="x", dbname="x"),  # noqa: S106
    )
    add_source(owner_engine, person.tenant_id, status="active", secret_ref=ref)
    try:
        message = new_mail(app_engine, owner_engine, store, account, ASHA)
        assert run_job(app_engine, owner_engine, store, admin, message) == "pending"
        assert links(owner_engine, person.tenant_id) == []
        (job,) = link_jobs(owner_engine, person.tenant_id)
        assert job.status == "pending"
    finally:
        purge(owner_engine, [person.tenant_id])
        (Path(get_settings().secrets_dir) / name).unlink(missing_ok=True)


# ---- the cache inside the job -------------------------------------------------------------


def test_a_second_message_from_the_same_sender_inside_five_minutes_does_not_ask_again(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, active_admin: Active
) -> None:
    admin, _ = active_admin
    person, account = admin
    system, cache = a_small_world(), TtlCache()
    first = new_mail(app_engine, owner_engine, store, account, ASHA)
    second = new_mail(app_engine, owner_engine, store, account, ASHA)
    run_job(app_engine, owner_engine, store, admin, first, system, cache)
    asked = system.lookups("email")
    run_job(app_engine, owner_engine, store, admin, second, system, cache)
    assert system.lookups("email") == asked
    assert [r.match_method for r in links(owner_engine, person.tenant_id)] == ["email", "email"]


def test_after_five_minutes_the_customer_system_is_asked_again(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, active_admin: Active
) -> None:
    admin, _ = active_admin
    _, account = admin
    system = a_small_world()
    now = [100.0]
    cache = TtlCache(ttl_s=300, max_entries=2000, clock=lambda: now[0])
    first = new_mail(app_engine, owner_engine, store, account, ASHA)
    second = new_mail(app_engine, owner_engine, store, account, ASHA)
    run_job(app_engine, owner_engine, store, admin, first, system, cache)
    asked = system.lookups("email")
    now[0] += 301
    run_job(app_engine, owner_engine, store, admin, second, system, cache)
    assert system.lookups("email") == asked + 1


def test_an_expired_cache_entry_is_never_used_when_the_customer_system_is_down(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, active_admin: Active
) -> None:
    admin, _ = active_admin
    person, account = admin
    system = a_small_world()
    now = [100.0]
    cache = TtlCache(ttl_s=300, max_entries=2000, clock=lambda: now[0])
    first = new_mail(app_engine, owner_engine, store, account, ASHA)
    second = new_mail(app_engine, owner_engine, store, account, ASHA)
    run_job(app_engine, owner_engine, store, admin, first, system, cache)
    now[0] += 301
    system.error = psycopg.OperationalError("connection refused")
    assert run_job(app_engine, owner_engine, store, admin, second, system, cache) == "pending"
    assert [r.message_id for r in links(owner_engine, person.tenant_id)] == [first]


# ---- classify enqueues the job -------------------------------------------------------------


def test_classify_queues_one_customer_job_per_message_when_the_tenant_has_an_active_source(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, active_admin: Active
) -> None:
    admin, _ = active_admin
    person, account = admin
    message = feed_raw(app_engine, store, account, PARCEL % uuid4().hex.encode())
    classify_all(app_engine, store, get_client())
    (job,) = link_jobs(owner_engine, person.tenant_id)
    assert job.payload == {"message_id": str(message)}  # ids only, no mail text
    assert job.dedupe_key == str(message)
    assert job.status == "pending"


@pytest.mark.parametrize("status", [None, "pending", "failed"])
def test_classify_queues_no_customer_job_without_an_active_source(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    admin: Admin,
    status: str | None,
) -> None:
    person, account = admin
    if status:
        add_source(owner_engine, person.tenant_id, status=status)
    try:
        feed_raw(app_engine, store, account, PARCEL % uuid4().hex.encode())
        classify_all(app_engine, store, get_client())
        assert link_jobs(owner_engine, person.tenant_id) == []
    finally:
        purge(owner_engine, [person.tenant_id])


def test_classify_does_not_queue_a_second_job_when_it_runs_again(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, active_admin: Active
) -> None:
    admin, _ = active_admin
    person, account = admin
    feed_raw(app_engine, store, account, PARCEL % uuid4().hex.encode())
    classify_all(app_engine, store, get_client())
    classify_all(app_engine, store, get_client())
    assert len(link_jobs(owner_engine, person.tenant_id)) == 1


def test_the_worker_registers_the_customer_link_handler(
    app_engine: Engine, store: ObjectStore
) -> None:
    from apps.worker.handlers import build_handlers

    assert KIND in build_handlers(app_engine, store)


# ---- logs ---------------------------------------------------------------------------------


def test_no_customer_value_or_mail_text_reaches_the_logs_during_the_job(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    active_admin: Active,
    caplog: pytest.LogCaptureFixture,
) -> None:
    admin, _ = active_admin
    _, account = admin
    system = a_small_world()
    caplog.set_level(logging.DEBUG)
    found = new_mail(app_engine, owner_engine, store, account, ASHA, "PRIVATE-BODY-MARKER")
    other = new_mail(
        app_engine, owner_engine, store, account, "stranger@mail-9.example", "call 98765 40002"
    )
    run_job(app_engine, owner_engine, store, admin, found, system)
    run_job(app_engine, owner_engine, store, admin, other, system)
    down = down_system(psycopg.OperationalError("connection refused to host db.internal"))
    third = new_mail(app_engine, owner_engine, store, account, "asha2@mail-1.example")
    run_job(app_engine, owner_engine, store, admin, third, down)
    for value in [*private_values(system), "PRIVATE-BODY-MARKER", "stranger@mail-9.example"]:
        assert str(value) not in caplog.text
    assert "db.internal" not in caplog.text


# ---- the real customer database (invented demo data, seed 4242) --------------------------


@pytest.fixture(scope="module")
def demo_loaded(owner_engine: Engine) -> None:
    from tests.integration.test_customer_connector import admin_dsn
    from zyrox.synthetic import customer_db

    try:
        customer_db.create_demo_customers(admin_dsn("postgres"), seed=4242)
    except psycopg.OperationalError as error:
        pytest.skip(f"cannot create the demo database: {type(error).__name__}")


def test_a_refund_sender_is_matched_against_the_real_demo_database(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    active_admin: Active,
    demo_loaded: None,
    caplog: pytest.LogCaptureFixture,
) -> None:
    from tests.integration.test_customer_connector import a_customer_with_a_refund

    admin, _ = active_admin
    person, account = admin
    customer, _order, refund = a_customer_with_a_refund()
    caplog.set_level(logging.DEBUG)
    message = new_mail(app_engine, owner_engine, store, account, customer.email)
    assert run_job(app_engine, owner_engine, store, admin, message) == "done"
    (row,) = links(owner_engine, person.tenant_id)
    assert (row.customer_ref, row.match_method, row.owner_verified) == (
        customer.key,
        "email",
        True,
    )
    for value in (customer.name, customer.email, customer.phone, str(refund.amount)):
        assert value not in caplog.text
    unknown = new_mail(app_engine, owner_engine, store, account, "nobody@mail-9.example")
    run_job(app_engine, owner_engine, store, admin, unknown)
    assert [r.match_method for r in links(owner_engine, person.tenant_id)][-1] == "none"


def test_the_demo_order_id_from_an_unknown_sender_is_unverified(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    active_admin: Active,
    demo_loaded: None,
) -> None:
    from tests.integration.test_customer_connector import a_customer_with_a_refund

    admin, _ = active_admin
    person, account = admin
    customer, order, _ = a_customer_with_a_refund()
    entities: list[dict[str, Any]] = [{"type": "order_id", "value": order.order_id}]
    message = new_mail(
        app_engine, owner_engine, store, account, "stranger@mail-9.example", entities=entities
    )
    run_job(app_engine, owner_engine, store, admin, message)
    (row,) = links(owner_engine, person.tenant_id)
    assert (row.customer_ref, row.match_method, row.owner_verified) == (
        customer.key,
        "order_id",
        False,
    )


def test_the_connection_limits_are_three_seconds_five_rows_and_five_seconds_to_connect() -> None:
    from zyrox.customer import connector

    assert connector.STATEMENT_TIMEOUT_MS == 3000
    assert connector.MAX_ROWS == 5
    assert connector.CONNECT_TIMEOUT_S == 5
    assert "statement_timeout=3000" in connector.SERVER_OPTIONS
    assert "default_transaction_read_only=on" in connector.SERVER_OPTIONS
