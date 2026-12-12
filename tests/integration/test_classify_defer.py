"""ADR-0020: when the model is down the classify job waits and retries; it never stores Other."""

import json
from typing import Any
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from apps.api.main import app
from tests.integration.fast_helpers import add_embedding
from tests.integration.fast_route_helpers import CountingEmbedder, insert_model, vec
from tests.integration.helpers import API, sign_in_fully
from tests.integration.test_classify import (
    PARCEL,
    PARCEL_ANSWER,
    Admin,
    admin,  # noqa: F401  (the fixture)
    api_uses_the_test_bucket,  # noqa: F401  (autouse fixture)
    feed,
    feed_raw,
    row,
)
from zyrox.classify import make_handler as classify_handler
from zyrox.common.storage import ObjectStore
from zyrox.llm import FakeBackend, LlmClient, LlmUnavailable, get_client
from zyrox.queue import Job, process


class _Real(FakeBackend):
    name = "ollama"


def down() -> LlmClient:
    def refuse(*_: object) -> str:
        raise LlmUnavailable("connection refused")

    return get_client(fake=_Real(refuse))


def up() -> LlmClient:
    return get_client(fake=_Real(lambda *_: PARCEL_ANSWER))


def job_of(owner: Engine, message: UUID) -> Any:
    with owner.connect() as c:
        return c.execute(
            text("select * from jobs where kind = 'classify' and payload->>'message_id' = :m"),
            {"m": str(message)},
        ).one()


def claim_mine(owner: Engine, tenant: UUID, kind: str) -> Job:
    """Claim only this tenant's job of `kind`, as `claim` does (a shared dev database has other
    tenants' live jobs that a test must never take)."""
    with owner.begin() as c:
        r = c.execute(
            text(
                "update jobs set status = 'running', attempts = attempts + 1, locked_at = now(),"
                " run_after = now() where id = (select id from jobs where tenant_id = :t and"
                " kind = :k and status = 'pending' order by id limit 1)"
                " returning id, tenant_id, kind, payload, attempts, max_attempts"
            ),
            {"t": tenant, "k": kind},
        ).one()
    return Job(r.id, r.tenant_id, r.kind, dict(r.payload), r.attempts, r.max_attempts)


def run_one(
    app_engine: Engine, owner: Engine, store: ObjectStore, client: LlmClient, tenant: UUID
) -> str | None:
    """Make this tenant's classify job due now, claim it and run the real handler once."""
    job = claim_mine(owner, tenant, "classify")
    return process(app_engine, job, {"classify": classify_handler(app_engine, store, client)})


def classifications(owner: Engine, tenant: UUID) -> int:
    with owner.connect() as c:
        return int(
            c.execute(
                text("select count(*) from classifications where tenant_id = :t"), {"t": tenant}
            ).scalar_one()
        )


def classified_events(owner: Engine, tenant: UUID) -> int:
    with owner.connect() as c:
        return int(
            c.execute(
                text(
                    "select count(*) from audit_events where tenant_id = :t"
                    " and action = 'message.classified'"
                ),
                {"t": tenant},
            ).scalar_one()
        )


def seconds_ahead(owner: Engine, job_id: int) -> float:
    with owner.connect() as c:
        return float(
            c.execute(
                text("select extract(epoch from run_after - now()) from jobs where id = :i"),
                {"i": job_id},
            ).scalar_one()
        )


def test_attempts_one_to_four_retry_with_backoff_and_store_nothing(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    admin: Admin,  # noqa: F811
) -> None:
    person, account = admin
    message = feed_raw(app_engine, store, account, PARCEL % uuid4().hex.encode())
    waits = []
    for attempt in range(1, 5):
        assert run_one(app_engine, owner_engine, store, down(), person.tenant_id) == "pending"
        job = job_of(owner_engine, message)
        assert (job.status, job.attempts, job.last_error) == ("pending", attempt, "LlmUnavailable")
        waits.append(seconds_ahead(owner_engine, job.id))
        assert row(owner_engine, message) is None
    for wait, base in zip(waits, (30, 60, 120, 240), strict=True):  # +/- 20 % jitter
        assert base * 0.75 <= wait <= base * 1.25
    assert classifications(owner_engine, person.tenant_id) == 0


def test_the_fifth_attempt_parks_the_job_for_an_hour_and_stores_nothing(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    admin: Admin,  # noqa: F811
) -> None:
    person, account = admin
    message = feed_raw(app_engine, store, account, PARCEL % uuid4().hex.encode())
    for _ in range(4):
        run_one(app_engine, owner_engine, store, down(), person.tenant_id)
    assert (
        run_one(app_engine, owner_engine, store, down(), person.tenant_id) == "pending"
    )  # never "dead"
    job = job_of(owner_engine, message)
    assert job.status == "pending"
    assert job.attempts == job.max_attempts - 1
    assert job.last_error == "LlmUnavailable"
    assert 55 * 60 <= seconds_ahead(owner_engine, job.id) <= 65 * 60
    assert row(owner_engine, message) is None
    assert classifications(owner_engine, person.tenant_id) == 0
    assert classified_events(owner_engine, person.tenant_id) == 0


def test_a_parked_job_keeps_trying_every_hour_and_never_dies(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    admin: Admin,  # noqa: F811
) -> None:
    person, account = admin
    message = feed_raw(app_engine, store, account, PARCEL % uuid4().hex.encode())
    for _ in range(5):
        run_one(app_engine, owner_engine, store, down(), person.tenant_id)
    for _ in range(3):  # three more hours of outage
        assert run_one(app_engine, owner_engine, store, down(), person.tenant_id) == "pending"
        job = job_of(owner_engine, message)
        assert (job.status, job.attempts) == ("pending", job.max_attempts - 1)
        assert 55 * 60 <= seconds_ahead(owner_engine, job.id) <= 65 * 60
    assert row(owner_engine, message) is None


def test_after_the_model_recovers_the_parked_job_classifies_normally_and_ends_done(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    admin: Admin,  # noqa: F811
) -> None:
    person, account = admin
    message = feed_raw(app_engine, store, account, PARCEL % uuid4().hex.encode())
    for _ in range(5):
        run_one(app_engine, owner_engine, store, down(), person.tenant_id)
    assert run_one(app_engine, owner_engine, store, up(), person.tenant_id) == "done"
    found = row(owner_engine, message)
    assert (found.topic, found.method, found.needs_person) == ("Delivery", "llm", False)
    assert "model_unavailable" not in (found.flags or [])
    assert job_of(owner_engine, message).status == "done"
    assert classifications(owner_engine, person.tenant_id) == 1
    assert classified_events(owner_engine, person.tenant_id) == 1


def test_a_phrase_rule_classifies_at_once_while_the_model_is_down(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    admin: Admin,  # noqa: F811
) -> None:
    person, account = admin
    message = feed(app_engine, store, account, "gmail_reply_plain")
    assert run_one(app_engine, owner_engine, store, down(), person.tenant_id) == "done"
    found = row(owner_engine, message)
    assert (found.topic, found.method) == ("Refunds", "rule")
    assert job_of(owner_engine, message).attempts == 1


def test_a_confident_fast_model_classifies_at_once_while_the_llm_is_down(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    admin: Admin,  # noqa: F811
) -> None:
    person, account = admin
    insert_model(owner_engine, person.tenant_id)
    message = feed_raw(app_engine, store, account, PARCEL % uuid4().hex.encode())
    add_embedding(owner_engine, person.tenant_id, message, vec(0, 5))
    job = claim_mine(owner_engine, person.tenant_id, "classify")
    handler = classify_handler(app_engine, store, down(), embedder=CountingEmbedder())
    assert process(app_engine, job, {"classify": handler}) == "done"
    assert row(owner_engine, message).method == "ml"
    with owner_engine.begin() as c:
        c.execute(text("delete from fast_models where tenant_id = :t"), {"t": person.tenant_id})


def test_fake_mode_still_stores_other_with_no_model_and_does_not_retry(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    admin: Admin,  # noqa: F811
) -> None:
    person, account = admin
    message = feed_raw(app_engine, store, account, PARCEL % uuid4().hex.encode())
    assert run_one(app_engine, owner_engine, store, get_client(), person.tenant_id) == "done"
    found = row(owner_engine, message)
    assert (found.topic, found.needs_person, found.flags) == ("Other", True, ["no_model"])


def test_invalid_model_output_still_stores_other_for_a_person(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    admin: Admin,  # noqa: F811
) -> None:
    person, account = admin
    message = feed_raw(app_engine, store, account, PARCEL % uuid4().hex.encode())
    junk = get_client(fake=_Real(lambda *_: "not json"))
    assert run_one(app_engine, owner_engine, store, junk, person.tenant_id) == "done"
    found = row(owner_engine, message)
    assert (found.topic, found.needs_person, found.flags) == (
        "Other",
        True,
        ["model_output_invalid"],
    )


def test_no_mail_text_reaches_the_job_row_or_the_audit_log_during_an_outage(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    admin: Admin,  # noqa: F811
) -> None:
    person, account = admin
    message = feed_raw(app_engine, store, account, PARCEL % uuid4().hex.encode())
    for _ in range(5):
        run_one(app_engine, owner_engine, store, down(), person.tenant_id)
    with owner_engine.connect() as c:
        events = c.execute(
            text("select * from audit_events where tenant_id = :t"), {"t": person.tenant_id}
        ).all()
    blob = json.dumps([str(job_of(owner_engine, message)), *map(str, events)])
    assert "parcel for order" not in blob and "ravi@example.test" not in blob
    assert "connection refused" not in blob


# --- the inbox shows the waiting state (ADR-0020 decision 3) --------------------------------


def test_a_waiting_message_is_listed_as_waiting_for_the_ai_and_counted_under_all_only(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    admin: Admin,  # noqa: F811
) -> None:
    person, account = admin
    message = feed_raw(app_engine, store, account, PARCEL % uuid4().hex.encode())
    run_one(app_engine, owner_engine, store, down(), person.tenant_id)
    web = TestClient(app)
    sign_in_fully(web, person)
    (item,) = web.get(f"{API}/messages").json()["items"]
    assert item["id"] == str(message)
    assert item["ai_state"] == "waiting_for_ai"
    assert not item["topic"]
    assert web.get(f"{API}/messages/topic-counts").json() == {"All": 1}
    assert web.get(f"{API}/messages", params={"needs_you": "true"}).json()["items"] == []
    assert web.get(f"{API}/messages/{message}").json()["ai_state"] == "waiting_for_ai"
    assert web.get(f"{API}/messages/{message}").json()["classification"] is None


def test_the_state_becomes_done_once_the_message_is_classified(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    admin: Admin,  # noqa: F811
) -> None:
    person, account = admin
    message = feed_raw(app_engine, store, account, PARCEL % uuid4().hex.encode())
    run_one(app_engine, owner_engine, store, down(), person.tenant_id)
    run_one(app_engine, owner_engine, store, up(), person.tenant_id)
    web = TestClient(app)
    sign_in_fully(web, person)
    (item,) = web.get(f"{API}/messages").json()["items"]
    assert (item["ai_state"], item["topic"]) == ("done", "Delivery")
    assert web.get(f"{API}/messages/{message}").json()["ai_state"] == "done"


def test_other_unclassified_mail_is_not_waiting_for_the_ai(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    admin: Admin,  # noqa: F811
) -> None:
    person, account = admin
    queued = feed_raw(app_engine, store, account, PARCEL % uuid4().hex.encode())
    no_job = feed_raw(app_engine, store, account, PARCEL % uuid4().hex.encode())
    other_error = feed_raw(app_engine, store, account, PARCEL % uuid4().hex.encode())
    with owner_engine.begin() as c:
        c.execute(text("delete from jobs where payload->>'message_id' = :m"), {"m": str(no_job)})
        c.execute(  # a pending job that failed for another reason
            text(
                "update jobs set last_error = 'ValueError', attempts = 1"
                " where payload->>'message_id' = :m"
            ),
            {"m": str(other_error)},
        )
    web = TestClient(app)
    sign_in_fully(web, person)
    states = {i["id"]: i["ai_state"] for i in web.get(f"{API}/messages").json()["items"]}
    assert states == {str(queued): "done", str(no_job): "done", str(other_error): "done"}


def test_a_classified_message_is_done_even_if_an_old_job_row_says_unavailable(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    admin: Admin,  # noqa: F811
) -> None:
    person, account = admin
    message = feed(app_engine, store, account, "gmail_reply_plain")
    run_one(app_engine, owner_engine, store, get_client(), person.tenant_id)  # classified by rule
    with owner_engine.begin() as c:
        c.execute(
            text(
                "update jobs set status = 'pending', last_error = 'LlmUnavailable'"
                " where payload->>'message_id' = :m"
            ),
            {"m": str(message)},
        )
    web = TestClient(app)
    sign_in_fully(web, person)
    assert web.get(f"{API}/messages/{message}").json()["ai_state"] == "done"
