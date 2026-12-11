"""M4.4b: trainings are serialised per tenant and mailbox; the model JSON gains blocked/profile."""

import threading
import time
from collections.abc import Callable, Iterator
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import Engine, text

from tests.integration.conftest import make_person  # noqa: F401 (fixture)
from tests.integration.fast_helpers import models, seed
from tests.integration.fast_route_helpers import seed_profiled
from tests.integration.helpers import Person
from tests.integration.test_classify import Admin, admin  # noqa: F401 (fixtures)
from zyrox.classify.fast import TrainReport, train

CLEAN = {"Delivery": 20, "Billing": 20, "Returns": 10}


@pytest.fixture(autouse=True)
def clean_fast_tables(owner_engine: Engine, admin: Admin) -> Iterator[None]:  # noqa: F811
    yield
    with owner_engine.begin() as c:
        c.execute(text("delete from fast_models where tenant_id = :t"), {"t": admin[0].tenant_id})


def lock_key(tenant: UUID, mailbox: str = "company") -> str:
    return f"fast_model:{tenant}:{mailbox}"


class Lock:
    """Holds the training lock of one tenant+mailbox from another connection until released."""

    def __init__(self, owner: Engine, key: str) -> None:
        self.connection = owner.connect()
        self.transaction = self.connection.begin()
        self.connection.execute(
            text("select pg_advisory_xact_lock(hashtextextended(:k, 0))"), {"k": key}
        )

    def release(self) -> None:
        self.transaction.commit()
        self.connection.close()


class Runner(threading.Thread):
    def __init__(self, work: Callable[[], TrainReport]) -> None:
        super().__init__(daemon=True)
        self.work = work
        self.report: TrainReport | None = None
        self.error: BaseException | None = None

    def run(self) -> None:
        try:
            self.report = self.work()
        except BaseException as error:
            self.error = error


def test_two_parallel_trainings_both_succeed_with_consecutive_versions(
    app_engine: Engine,
    owner_engine: Engine,
    admin: Admin,  # noqa: F811
) -> None:
    person, _ = admin
    seed(owner_engine, person.tenant_id, CLEAN)
    gate = threading.Barrier(2)

    def work() -> TrainReport:
        gate.wait()
        return train(app_engine, person.tenant_id, "company")

    runners = [Runner(work), Runner(work)]
    for r in runners:
        r.start()
    for r in runners:
        r.join(60)
    assert [r.error for r in runners] == [None, None]
    versions = sorted(r.report.version for r in runners if r.report)
    assert versions == [1, 2]
    stored = [m.version for m in models(owner_engine, person.tenant_id)]  # type: ignore[attr-defined]
    assert stored == [1, 2]


def test_a_training_waits_for_the_lock_and_then_uses_the_labels_saved_meanwhile(
    app_engine: Engine,
    owner_engine: Engine,
    admin: Admin,  # noqa: F811
) -> None:
    person, _ = admin
    seed(owner_engine, person.tenant_id, CLEAN)
    held = Lock(owner_engine, lock_key(person.tenant_id))
    runner = Runner(lambda: train(app_engine, person.tenant_id, "company"))
    runner.start()
    time.sleep(1.0)
    assert runner.is_alive()  # blocked behind the lock, nothing stored yet
    assert models(owner_engine, person.tenant_id) == []
    seed(owner_engine, person.tenant_id, {"Delivery": 5}, seed_value=9)  # five labels arrive
    held.release()
    runner.join(60)
    assert runner.error is None and runner.report is not None
    assert runner.report.labelled == 55  # read after the lock was given up, so it saw all of them
    assert runner.report.version == 1


def test_trainings_of_different_tenants_do_not_block_each_other(
    app_engine: Engine,
    owner_engine: Engine,
    admin: Admin,  # noqa: F811
    make_person: Callable[..., Person],  # noqa: F811
) -> None:
    person, _ = admin
    other = make_person(role="admin")
    seed(owner_engine, person.tenant_id, CLEAN)
    seed(owner_engine, other.tenant_id, CLEAN)
    held = Lock(owner_engine, lock_key(person.tenant_id))
    try:
        mine = Runner(lambda: train(app_engine, person.tenant_id, "company"))
        theirs = Runner(lambda: train(app_engine, other.tenant_id, "company"))
        mine.start()
        theirs.start()
        theirs.join(30)
        assert not theirs.is_alive() and theirs.error is None  # finished while A is locked
        assert theirs.report is not None and theirs.report.active is True
        assert mine.is_alive()
    finally:
        held.release()
    mine.join(60)
    assert mine.error is None
    with owner_engine.begin() as c:
        for table in ("email_embeddings", "corrections", "classifications"):
            c.execute(text(f"delete from {table} where tenant_id = :t"), {"t": other.tenant_id})  # noqa: S608
        c.execute(text("delete from fast_models where tenant_id = :t"), {"t": other.tenant_id})
        for table in ("inbound_messages", "channel_accounts"):
            c.execute(text(f"delete from {table} where tenant_id = :t"), {"t": other.tenant_id})  # noqa: S608


def test_the_lock_is_per_mailbox_type(
    app_engine: Engine,
    owner_engine: Engine,
    admin: Admin,  # noqa: F811
) -> None:
    person, _ = admin
    seed(owner_engine, person.tenant_id, CLEAN, mailbox_type="personal")
    held = Lock(owner_engine, lock_key(person.tenant_id, "company"))
    try:
        runner = Runner(lambda: train(app_engine, person.tenant_id, "personal"))
        runner.start()
        runner.join(30)
        assert not runner.is_alive() and runner.error is None
    finally:
        held.release()


def stored_json(owner: Engine, tenant: UUID) -> Any:
    (stored,) = models(owner, tenant)
    return stored


def test_training_keeps_action_needed_topics_as_blocked_classes_not_in_topics(
    app_engine: Engine,
    owner_engine: Engine,
    admin: Admin,  # noqa: F811
) -> None:
    person, _ = admin
    seed(
        owner_engine,
        person.tenant_id,
        {"Delivery": 20, "Billing": 20, "Returns": 10, "Complaint": 10},
        action_needed=frozenset({"Complaint"}),
    )
    report = train(app_engine, person.tenant_id, "company")
    assert report.active is True
    assert "Complaint" not in report.topics
    stored = stored_json(owner_engine, person.tenant_id)
    assert "Complaint" not in stored.topics
    assert "Complaint" in stored.model["topics"]  # still a class in the fit
    assert len(stored.model["weights"]) == len(stored.model["topics"]) == 4
    assert stored.model["blocked"] == ["Complaint"]
    assert stored.trained_on == 50  # the blocked labels are not counted toward the 50


def test_blocked_labels_do_not_count_toward_the_fifty(
    app_engine: Engine,
    owner_engine: Engine,
    admin: Admin,  # noqa: F811
) -> None:
    person, _ = admin
    seed(
        owner_engine,
        person.tenant_id,
        {"Delivery": 20, "Billing": 20, "Returns": 5, "Complaint": 10},
        action_needed=frozenset({"Complaint"}),
    )
    report = train(app_engine, person.tenant_id, "company")
    assert report.active is False and "not enough labels" in report.reason


def test_the_model_json_holds_profile_embedding_model_and_an_empty_blocked_list(
    app_engine: Engine,
    owner_engine: Engine,
    admin: Admin,  # noqa: F811
) -> None:
    person, _ = admin
    seed_profiled(
        owner_engine,
        person.tenant_id,
        {
            "Delivery": [("DELIVERY_ISSUE", "info_only", 10), ("ORDER_STATUS", "promotional", 5)],
            "Billing": [("PAYMENT_ISSUE", "info_only", 10), ("INVOICE_REQUEST", "info_only", 10)],
            "Refunds": [("REFUND_STATUS", "info_only", 15)],
        },
    )
    assert train(app_engine, person.tenant_id, "company").active is True
    body = stored_json(owner_engine, person.tenant_id).model
    assert body["blocked"] == []
    assert body["embedding_model"] == "bge-m3"  # the model that made the stored vectors
    assert body["profile"]["Delivery"] == {"intent": "DELIVERY_ISSUE", "action_level": "info_only"}
    assert body["profile"]["Billing"]["intent"] == "INVOICE_REQUEST"  # tie: first by name
    assert body["profile"]["Refunds"]["intent"] == "REFUND_STATUS"
