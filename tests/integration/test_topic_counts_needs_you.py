"""FIX-NY: the topic chips count the same mail the "Needs you" list shows."""

from collections.abc import Callable
from typing import Any
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import Engine

from apps.api.main import app
from tests.integration.helpers import API, Person, sign_in_fully
from tests.integration.test_assist import run_all
from tests.integration.test_classify import (
    BANK,
    Admin,
    admin,  # noqa: F401  (the fixture)
    api_uses_the_test_bucket,  # noqa: F401  (autouse fixture)
    feed_raw,
    make_personal,
    personal_answer,
)
from zyrox.common.storage import ObjectStore
from zyrox.llm import FakeBackend, get_client

# (topic, action level): two topics need the owner, one topic only has FYI mail.
MAIL = [
    ("Order/delivery", "action_needed"),
    ("Order/delivery", "info_only"),
    ("Bank/transaction", "action_needed"),
    ("Bank/transaction", "action_needed"),
    ("Newsletter/promo", "promotional"),
]


def _load(app_engine: Engine, owner_engine: Engine, store: ObjectStore, account: Any) -> None:
    make_personal(owner_engine, account)
    for topic, level in MAIL:
        feed_raw(app_engine, store, account, BANK % uuid4().hex.encode())

        def answer(_m: Any, _s: Any, topic: str = topic, level: str = level) -> str:
            return personal_answer(topic, "PAYMENT_DUE", level)

        run_all(app_engine, store, get_client(fake=FakeBackend(answer)))


def _listed_per_topic(web: TestClient, topics: list[str]) -> dict[str, int]:
    found: dict[str, int] = {}
    for topic in topics:
        items = web.get(
            f"{API}/messages", params={"needs_you": "true", "topic": topic, "limit": 100}
        ).json()["items"]
        if items:
            found[topic] = len(items)
    return found


def test_topic_counts_with_needs_you_match_the_needs_you_list(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    admin: Admin,  # noqa: F811
) -> None:
    person, account = admin
    _load(app_engine, owner_engine, store, account)
    web = TestClient(app)
    sign_in_fully(web, person)

    counts = web.get(f"{API}/messages/topic-counts", params={"needs_you": "true"}).json()
    listed = web.get(f"{API}/messages", params={"needs_you": "true", "limit": 100}).json()["items"]

    assert counts["All"] == len(listed) == 3
    assert {k: v for k, v in counts.items() if k != "All"} == _listed_per_topic(
        web, ["Order/delivery", "Bank/transaction", "Newsletter/promo"]
    )
    assert counts == {"All": 3, "Bank/transaction": 2, "Order/delivery": 1}
    assert "Newsletter/promo" not in counts  # a topic with nothing for you has no chip


def test_topic_counts_without_the_flag_still_cover_all_mail(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    admin: Admin,  # noqa: F811
) -> None:
    person, account = admin
    _load(app_engine, owner_engine, store, account)
    web = TestClient(app)
    sign_in_fully(web, person)

    everything = {"All": 5, "Bank/transaction": 2, "Order/delivery": 2, "Newsletter/promo": 1}
    assert web.get(f"{API}/messages/topic-counts").json() == everything
    assert web.get(f"{API}/messages/topic-counts", params={"needs_you": "false"}).json() == (
        everything
    )


def test_needs_you_topic_counts_are_empty_when_nothing_needs_you_and_stay_in_the_tenant(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    admin: Admin,  # noqa: F811
    make_person: Callable[..., Person],
) -> None:
    person, account = admin
    _load(app_engine, owner_engine, store, account)

    other = make_person(role="agent")
    stranger = TestClient(app)
    sign_in_fully(stranger, other)
    assert stranger.get(f"{API}/messages/topic-counts", params={"needs_you": "true"}).json() == {
        "All": 0
    }
    assert person.tenant_id != other.tenant_id


def test_needs_you_topic_counts_combine_with_the_range(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    admin: Admin,  # noqa: F811
) -> None:
    person, account = admin
    _load(app_engine, owner_engine, store, account)
    web = TestClient(app)
    sign_in_fully(web, person)
    # All the mail was received just now, so "today" keeps all of it.
    assert web.get(
        f"{API}/messages/topic-counts", params={"needs_you": "true", "range": "today"}
    ).json() == {"All": 3, "Bank/transaction": 2, "Order/delivery": 1}
