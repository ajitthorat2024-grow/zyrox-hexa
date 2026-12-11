"""M4.4c: a saved topic label queues one delayed retrain job; the job trains and never fails.

The dev worker may be running and would take queued jobs, so nothing here waits for the queue:
the retrain jobs queued by corrections are 10 minutes away, and the jobs that are run are inserted
as already `running` and handed to `process` by the test.
"""

import json
import logging
from collections.abc import Iterator
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from apps.api.main import app
from tests.integration.fast_helpers import add_message, models, seed, user_of
from tests.integration.helpers import API, csrf, sign_in_fully
from tests.integration.test_classify import (
    Admin,
    admin,  # noqa: F401 (fixture)
    api_uses_the_test_bucket,  # noqa: F401 (autouse fixture)
)
from zyrox.classify import fast
from zyrox.classify.corrections import correct
from zyrox.common.db import tenant_session
from zyrox.queue import Job, process

KIND = "train_fast_tier"
CLEAN = {"Delivery": 20, "Billing": 20, "Returns": 10}
PRIVATE = ("Invented subject", "sender@example.test", "invented reason")


@pytest.fixture(autouse=True)
def clean_models(owner_engine: Engine, admin: Admin) -> Iterator[None]:  # noqa: F811
    yield
    with owner_engine.begin() as c:
        c.execute(text("delete from fast_models where tenant_id = :t"), {"t": admin[0].tenant_id})


def classified(owner: Engine, admin: Admin, topic: str = "Delivery") -> UUID:  # noqa: F811
    person, account = admin
    message = add_message(owner, person.tenant_id, account.id)
    with owner.begin() as c:
        c.execute(
            text(
                "insert into classifications (tenant_id, inbound_message_id, topic, intent,"
                " confidence, method, action_level) values (:t, :m, :topic, 'DELIVERY_ISSUE',"
                " 0.9, 'llm', 'info_only')"
            ),
            {"t": person.tenant_id, "m": message, "topic": topic},
        )
    return message


def save(
    app_engine: Engine, owner: Engine, tenant: UUID, message: UUID, field: str, value: str, why: str
) -> str:
    with tenant_session(app_engine, tenant) as session:
        return correct(session, tenant, user_of(owner, tenant), message, field, value, why)  # type: ignore[arg-type]  # plain str


def queued(owner: Engine, tenant: UUID) -> list[Any]:
    with owner.connect() as c:
        return list(
            c.execute(
                text(
                    "select id, status, payload, dedupe_key,"
                    " extract(epoch from (run_after - now())) as ahead from jobs"
                    " where tenant_id = :t and kind = :k order by id"
                ),
                {"t": tenant, "k": KIND},
            ).all()
        )


def running_job(owner: Engine, tenant: UUID, payload: dict[str, Any]) -> Job:
    """A job the test itself holds as `running`, so the dev worker cannot claim it."""
    with owner.begin() as c:
        job_id = c.execute(
            text(
                "insert into jobs (tenant_id, kind, payload, status, attempts, locked_at)"
                " values (:t, :k, cast(:p as jsonb), 'running', 1, now()) returning id"
            ),
            {"t": tenant, "k": KIND, "p": json.dumps(payload)},
        ).scalar_one()
    return Job(int(job_id), tenant, KIND, payload, 1, 5)


def status_of(owner: Engine, job: Job) -> Any:
    with owner.connect() as c:
        return c.execute(
            text("select status, last_error from jobs where id = :i"), {"i": job.id}
        ).one()


# ---------------------------------------------------------------- queueing


def test_saving_a_topic_correction_queues_one_retrain_job_ten_minutes_ahead(
    app_engine: Engine,
    owner_engine: Engine,
    admin: Admin,  # noqa: F811
) -> None:
    person, _ = admin
    message = classified(owner_engine, admin)
    assert (
        save(app_engine, owner_engine, person.tenant_id, message, "topic", "Billing", "why") == "ok"
    )
    (job,) = queued(owner_engine, person.tenant_id)
    assert job.status == "pending"
    assert job.payload == {"mailbox_type": "company"}
    assert 9 * 60 <= job.ahead <= 10 * 60 + 5


def test_the_route_queues_the_job_too(
    app_engine: Engine,
    owner_engine: Engine,
    admin: Admin,  # noqa: F811
) -> None:
    person, _ = admin
    message = classified(owner_engine, admin)
    web = TestClient(app)
    sign_in_fully(web, person)
    reply = web.post(
        f"{API}/messages/{message}/corrections",
        json={"field": "topic", "new_value": "Complaints", "reason": "invented reason"},
        headers=csrf(web),
    )
    assert reply.status_code == 204
    assert len(queued(owner_engine, person.tenant_id)) == 1


def test_the_job_is_queued_in_the_same_transaction_as_the_correction(
    app_engine: Engine,
    owner_engine: Engine,
    admin: Admin,  # noqa: F811
) -> None:
    person, _ = admin
    message = classified(owner_engine, admin)
    with pytest.raises(RuntimeError), tenant_session(app_engine, person.tenant_id) as session:
        correct(
            session,
            person.tenant_id,
            user_of(owner_engine, person.tenant_id),
            message,
            "topic",
            "Billing",
            "why",
        )
        raise RuntimeError("something after the correction failed")
    assert queued(owner_engine, person.tenant_id) == []
    with owner_engine.connect() as c:
        saved = c.execute(
            text("select count(*) from corrections where tenant_id = :t"), {"t": person.tenant_id}
        ).scalar_one()
        topic = c.execute(
            text("select topic from classifications where inbound_message_id = :m"), {"m": message}
        ).scalar_one()
    assert (saved, topic) == (0, "Delivery")


def test_five_corrections_in_the_window_leave_one_pending_job(
    app_engine: Engine,
    owner_engine: Engine,
    admin: Admin,  # noqa: F811
) -> None:
    person, _ = admin
    for value in ("Billing", "Complaints", "Billing", "Complaints", "Billing"):
        message = classified(owner_engine, admin)
        assert (
            save(app_engine, owner_engine, person.tenant_id, message, "topic", value, "why") == "ok"
        )
    jobs = queued(owner_engine, person.tenant_id)
    assert len(jobs) == 1 and jobs[0].status == "pending"


def test_confirming_the_topic_also_queues_the_job(
    app_engine: Engine,
    owner_engine: Engine,
    admin: Admin,  # noqa: F811
) -> None:
    person, _ = admin
    message = classified(owner_engine, admin)
    assert (
        save(app_engine, owner_engine, person.tenant_id, message, "topic", "Delivery", "") == "ok"
    )
    assert len(queued(owner_engine, person.tenant_id)) == 1


def test_an_intent_correction_queues_nothing(
    app_engine: Engine,
    owner_engine: Engine,
    admin: Admin,  # noqa: F811
) -> None:
    person, _ = admin
    message = classified(owner_engine, admin)
    outcome = save(
        app_engine, owner_engine, person.tenant_id, message, "intent", "COMPLAINT", "why"
    )
    assert outcome == "ok" and queued(owner_engine, person.tenant_id) == []


@pytest.mark.parametrize(
    ("value", "why", "outcome"),
    [("Billing", "", "bad_reason"), ("Not a topic", "why", "unknown_value")],
)
def test_a_refused_correction_queues_nothing(
    app_engine: Engine,
    owner_engine: Engine,
    admin: Admin,  # noqa: F811
    value: str,
    why: str,
    outcome: str,
) -> None:
    person, _ = admin
    message = classified(owner_engine, admin)
    assert save(app_engine, owner_engine, person.tenant_id, message, "topic", value, why) == outcome
    assert queued(owner_engine, person.tenant_id) == []


def test_a_correction_for_mail_that_is_not_there_queues_nothing(
    app_engine: Engine,
    owner_engine: Engine,
    admin: Admin,  # noqa: F811
) -> None:
    person, _ = admin
    outcome = save(app_engine, owner_engine, person.tenant_id, uuid4(), "topic", "Billing", "why")
    assert outcome == "missing" and queued(owner_engine, person.tenant_id) == []


# ---------------------------------------------------------------- running the job


def test_running_the_job_twice_adds_two_versions_and_neither_run_fails(
    app_engine: Engine,
    owner_engine: Engine,
    admin: Admin,  # noqa: F811
) -> None:
    person, _ = admin
    seed(owner_engine, person.tenant_id, CLEAN)
    handlers = {KIND: fast.make_handler(app_engine)}
    for _ in range(2):
        job = running_job(owner_engine, person.tenant_id, {"mailbox_type": "company"})
        assert process(app_engine, job, handlers) == "done"
        assert status_of(owner_engine, job).status == "done"
    stored = models(owner_engine, person.tenant_id)
    assert [m.version for m in stored] == [1, 2]  # type: ignore[attr-defined]  # row attributes
    assert all(m.mailbox_type == "company" for m in stored)  # type: ignore[attr-defined]


def test_a_job_with_nothing_to_train_on_still_succeeds_and_stores_an_inactive_version(
    app_engine: Engine,
    owner_engine: Engine,
    admin: Admin,  # noqa: F811
) -> None:
    person, _ = admin
    job = running_job(owner_engine, person.tenant_id, {"mailbox_type": "company"})
    assert process(app_engine, job, {KIND: fast.make_handler(app_engine)}) == "done"
    (only,) = models(owner_engine, person.tenant_id)
    assert only.active is False  # type: ignore[attr-defined]


@pytest.mark.parametrize(
    "payload", [{}, {"mailbox_type": "work"}, {"mailbox_type": None}, {"mailbox_type": 3}]
)
def test_a_job_with_a_missing_or_unknown_mailbox_type_ends_dead_and_writes_no_model(
    app_engine: Engine,
    owner_engine: Engine,
    admin: Admin,  # noqa: F811
    payload: dict[str, Any],
) -> None:
    person, _ = admin
    seed(owner_engine, person.tenant_id, CLEAN)
    job = running_job(owner_engine, person.tenant_id, payload)
    assert process(app_engine, job, {KIND: fast.make_handler(app_engine)}) == "dead"
    found = status_of(owner_engine, job)
    assert (found.status, found.last_error) == ("dead", "PermanentError")
    assert models(owner_engine, person.tenant_id) == []


def test_the_payload_and_the_stored_model_hold_no_mail_text(
    app_engine: Engine,
    owner_engine: Engine,
    admin: Admin,  # noqa: F811
) -> None:
    person, _ = admin
    seed(owner_engine, person.tenant_id, CLEAN)
    message = classified(owner_engine, admin)
    save(app_engine, owner_engine, person.tenant_id, message, "topic", "Billing", "invented reason")
    (job,) = queued(owner_engine, person.tenant_id)
    assert set(job.payload) == {"mailbox_type"}
    fast.train(app_engine, person.tenant_id, "company")
    with owner_engine.connect() as c:
        stored = c.execute(
            text("select topics::text || model::text from fast_models where tenant_id = :t"),
            {"t": person.tenant_id},
        ).scalar_one()
    for private in PRIVATE:
        assert private not in stored and private not in json.dumps(job.payload)


def test_the_logs_of_a_job_run_hold_ids_counts_and_topic_names_only(
    app_engine: Engine,
    owner_engine: Engine,
    admin: Admin,  # noqa: F811
    caplog: pytest.LogCaptureFixture,
) -> None:
    person, _ = admin
    seed(owner_engine, person.tenant_id, CLEAN)
    job = running_job(owner_engine, person.tenant_id, {"mailbox_type": "company"})
    with caplog.at_level(logging.DEBUG):
        process(app_engine, job, {KIND: fast.make_handler(app_engine)})
    for private in PRIVATE:
        assert private not in caplog.text
    assert "fast tier trained" in caplog.text
