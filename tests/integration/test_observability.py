"""AI observability (ADR-0017): traces without mail text, metrics behind a token, AI Health."""

import json
import logging
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from prometheus_client import CollectorRegistry
from sqlalchemy import Engine, text

from apps.api.main import app
from tests.integration.helpers import API, Person, sign_in_fully
from tests.integration.test_classify import (
    BANK,
    PARCEL,
    PARCEL_ANSWER,
    Admin,
    admin,  # noqa: F401  (the fixture)
    api_uses_the_test_bucket,  # noqa: F401  (autouse fixture)
    classify_all,
    feed_raw,
    make_personal,
    model,
    personal_answer,
)
from zyrox.common.config import get_settings
from zyrox.common.storage import ObjectStore
from zyrox.llm import FakeBackend, get_client
from zyrox.observability import DbTracer, MultiTracer, PromTracer, set_tracer
from zyrox.observability.metrics import DbCollector, authorized, render
from zyrox.retention import purge_tenant

TOKEN = "test-metrics-token"  # noqa: S105


@pytest.fixture
def traced(app_engine: Engine) -> Iterator[CollectorRegistry]:
    registry = CollectorRegistry()
    set_tracer(MultiTracer(DbTracer(app_engine), PromTracer(registry)))
    yield registry
    from zyrox.observability.tracing import _NoTracer

    set_tracer(_NoTracer())


@pytest.fixture
def metrics_on(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("METRICS_TOKEN", TOKEN)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def calls(owner_engine: Engine, tenant: UUID) -> list[Any]:
    with owner_engine.connect() as c:
        return list(
            c.execute(
                text("select * from llm_calls where tenant_id = :t order by id"), {"t": tenant}
            ).all()
        )


def test_every_model_call_is_traced_with_numbers_and_no_mail_text(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    admin: Admin,  # noqa: F811
    traced: CollectorRegistry,
    caplog: pytest.LogCaptureFixture,
) -> None:
    person, account = admin
    feed_raw(app_engine, store, account, PARCEL % uuid4().hex.encode())
    with caplog.at_level(logging.DEBUG):
        classify_all(app_engine, store, model(PARCEL_ANSWER))
    rows = calls(owner_engine, person.tenant_id)
    # action_needed is borderline: one call at temperature 0 and two more samples.
    assert len(rows) == 3
    assert {(r.prompt_id, r.mailbox_type, r.result, r.retries) for r in rows} == {
        ("classify", "company", "ok", 0)
    }
    assert all(r.agreement == 3 and r.latency_ms >= 0 for r in rows)
    everything = json.dumps([[str(v) for v in r] for r in rows])
    for private in ("Parcel never came", "88231", "Ravi", "ravi@example.test"):
        assert private not in everything and private not in caplog.text
    text_columns = {
        "prompt_id",
        "model",
        "mailbox_type",
        "result",
        "error",
    }
    with owner_engine.connect() as c:
        kinds: dict[str, str] = dict(
            c.execute(
                text(
                    "select column_name, data_type from information_schema.columns"
                    " where table_name = 'llm_calls'"
                )
            ).all()
        )
    assert {name for name, kind in kinds.items() if kind == "text"} == text_columns
    sample = traced.get_sample_value(
        "zyrox_llm_calls_total", {"prompt": "classify", "mailbox_type": "company", "result": "ok"}
    )
    assert sample == 3


def test_a_json_retry_and_a_failed_call_are_traced_too(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    admin: Admin,  # noqa: F811
    traced: CollectorRegistry,
) -> None:
    person, account = admin
    make_personal(owner_engine, account)
    feed_raw(app_engine, store, account, BANK % uuid4().hex.encode())
    good = personal_answer("Bank/transaction")
    turn = iter(["not json", good, good, good])
    classify_all(app_engine, store, get_client(fake=FakeBackend(lambda *_: next(turn))))
    rows = calls(owner_engine, person.tenant_id)
    assert [r.retries for r in rows] == [1, 0, 0]  # the retry made it borderline: 3 samples
    assert {r.mailbox_type for r in rows} == {"personal"}

    feed_raw(app_engine, store, account, BANK % uuid4().hex.encode())
    classify_all(app_engine, store, get_client(fake=FakeBackend(lambda *_: "never json")))
    bad = calls(owner_engine, person.tenant_id)[3:]
    assert len(bad) >= 1 and all(r.result == "invalid" and r.error for r in bad)


def test_traces_older_than_retention_are_purged_with_the_mail(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    admin: Admin,  # noqa: F811
) -> None:
    person, _ = admin
    old = datetime.now(UTC) - timedelta(days=100)
    with owner_engine.begin() as c:
        for when in (old, datetime.now(UTC)):
            c.execute(
                text(
                    "insert into llm_calls (tenant_id, mailbox_type, prompt_id, prompt_version,"
                    " model, latency_ms, result, created_at) values (:t, 'personal', 'classify',"
                    " 4, 'm', 5, 'ok', :w)"
                ),
                {"t": person.tenant_id, "w": when},
            )
    purge_tenant(app_engine, store, person.tenant_id, 90)
    assert len(calls(owner_engine, person.tenant_id)) == 1


def test_metrics_exist_only_with_the_right_token_and_hold_counts_only(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    admin: Admin,  # noqa: F811
    metrics_on: None,
) -> None:
    person, account = admin
    feed_raw(app_engine, store, account, PARCEL % uuid4().hex.encode())
    classify_all(app_engine, store, model(PARCEL_ANSWER))
    with owner_engine.begin() as c:
        c.execute(
            text("insert into eval_runs (tenant_id, labelled, accuracy) values (:t, 20, 0.75)"),
            {"t": person.tenant_id},
        )
    web = TestClient(app)
    assert web.get("/metrics").status_code == 404
    assert web.get("/metrics", headers={"Authorization": "Bearer wrong"}).status_code == 404
    page = web.get("/metrics", headers={"Authorization": f"Bearer {TOKEN}"})
    assert page.status_code == 200
    for name in (
        "zyrox_classified_total",
        "zyrox_queue_depth",
        "zyrox_queue_oldest_age_seconds",
        "zyrox_eval_accuracy",
        "zyrox_corrections_total",
    ):
        assert name in page.text
    assert "Parcel" not in page.text and "88231" not in page.text


def test_metrics_are_off_when_no_token_is_set(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("METRICS_TOKEN", "")
    get_settings.cache_clear()
    try:
        assert (
            TestClient(app).get("/metrics", headers={"Authorization": "Bearer "}).status_code == 404
        )
    finally:
        get_settings.cache_clear()
    assert not authorized("Bearer x", "")


def test_the_collector_reports_auto_and_person_counts(
    app_engine: Engine,
    store: ObjectStore,
    admin: Admin,  # noqa: F811
) -> None:
    _, account = admin
    feed_raw(app_engine, store, account, PARCEL % uuid4().hex.encode())
    classify_all(app_engine, store, model(PARCEL_ANSWER))
    registry = CollectorRegistry()
    registry.register(DbCollector(app_engine))
    body = render(registry)[0].decode()
    assert "zyrox_classified_auto_total" in body and "zyrox_classified_to_person_total" in body


def test_ai_health_is_for_admins_and_shows_this_tenant_only(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    admin: Admin,  # noqa: F811
    make_person: Callable[..., Person],
    traced: CollectorRegistry,
) -> None:
    person, account = admin  # the fixture's person is an agent
    feed_raw(app_engine, store, account, PARCEL % uuid4().hex.encode())
    classify_all(app_engine, store, model(PARCEL_ANSWER))
    agent = TestClient(app)
    sign_in_fully(agent, person)
    assert agent.get(f"{API}/ai-ops").status_code == 403

    boss = make_person(role="admin")
    with owner_engine.begin() as c:
        c.execute(
            text(
                "insert into llm_calls (tenant_id, mailbox_type, prompt_id, prompt_version, model,"
                " latency_ms, result) values (:t, 'company', 'classify', 4, 'm', 900, 'ok')"
            ),
            {"t": boss.tenant_id},
        )
    web = TestClient(app)
    sign_in_fully(web, boss)
    body = web.get(f"{API}/ai-ops").json()
    assert body["classified_24h"] == 0 and body["error_rate"] == 0.0
    assert [c["latency_ms"] for c in body["recent_calls"]] == [900]
    assert body["eval_accuracy"] is None
