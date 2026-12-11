"""M4.4a: the classify handler stores one embedding per message, and nothing else changes."""

import logging
from collections.abc import Iterator
from uuid import UUID

import pytest
from sqlalchemy import Engine, text

from tests.integration.fast_helpers import add_account, add_message
from tests.integration.test_classify import (
    PARCEL,
    PARCEL_ANSWER,
    Admin,
    admin,  # noqa: F401 (fixture)
    feed,
    feed_raw,
    row,
)
from zyrox.classify import make_handler as classify_handler
from zyrox.classify.fast import MAX_TEXT_CHARS, embed_message
from zyrox.common.db import tenant_session
from zyrox.common.storage import ObjectStore
from zyrox.llm import FakeBackend, FakeEmbedder, LlmClient, LlmUnavailable, get_client
from zyrox.llm.embeddings import Embedder
from zyrox.queue import run_once
from zyrox.retention import purge_tenant

MARKER_PHRASE = "zebra-quartz-meadow-ninety"


class CountingEmbedder:
    dimensions = 1024

    def __init__(self) -> None:
        self.calls: list[list[str]] = []
        self._fake = FakeEmbedder()

    def embed(self, texts: list[str]) -> list[list[float]]:
        self.calls.append(list(texts))
        return self._fake.embed(texts)


class DownEmbedder:
    dimensions = 1024

    def embed(self, texts: list[str]) -> list[list[float]]:
        raise LlmUnavailable("embedding call failed (ConnectError)")


@pytest.fixture(autouse=True)
def clean_fast_tables(owner_engine: Engine, admin: Admin) -> Iterator[None]:  # noqa: F811
    yield
    with owner_engine.begin() as c:
        c.execute(text("delete from fast_models where tenant_id = :t"), {"t": admin[0].tenant_id})


def classify(app_engine: Engine, store: ObjectStore, client: LlmClient, embedder: Embedder) -> None:
    handlers = {"classify": classify_handler(app_engine, store, client, embedder=embedder)}
    while run_once(app_engine, handlers):
        pass


def embeddings(owner_engine: Engine, message: UUID) -> list[object]:
    with owner_engine.connect() as c:
        return list(
            c.execute(
                text(
                    "select message_id, tenant_id, model from email_embeddings"
                    " where message_id = :m"
                ),
                {"m": message},
            ).all()
        )


def parcel(app_engine: Engine, store: ObjectStore, account: object, body: str = "") -> UUID:
    data = PARCEL % b"x" + body.encode()
    return feed_raw(app_engine, store, account, data)  # type: ignore[arg-type]


def test_classifying_a_message_stores_exactly_one_embedding_for_its_tenant(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    admin: Admin,  # noqa: F811
) -> None:
    person, account = admin
    message = parcel(app_engine, store, account)
    embedder = CountingEmbedder()
    classify(app_engine, store, get_client(fake=FakeBackend(lambda *_: PARCEL_ANSWER)), embedder)
    found = embeddings(owner_engine, message)
    assert len(found) == 1
    assert found[0].tenant_id == person.tenant_id  # type: ignore[attr-defined]
    assert len(embedder.calls) == 1 and len(embedder.calls[0]) == 1


def test_reclassifying_reuses_the_stored_embedding(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    admin: Admin,  # noqa: F811
) -> None:
    _, account = admin
    message = parcel(app_engine, store, account)
    embedder = CountingEmbedder()
    client = get_client(fake=FakeBackend(lambda *_: PARCEL_ANSWER))
    classify(app_engine, store, client, embedder)
    with owner_engine.begin() as c:  # what scripts.reclassify does: drop the answer, queue again
        c.execute(text("delete from classifications where inbound_message_id = :m"), {"m": message})
        c.execute(
            text(
                "insert into jobs (tenant_id, kind, payload) values (:t, 'classify',"
                " cast(:p as jsonb))"
            ),
            {"t": admin[0].tenant_id, "p": f'{{"message_id": "{message}"}}'},
        )
    classify(app_engine, store, client, embedder)
    assert row(owner_engine, message) is not None
    assert len(embedder.calls) == 1  # embedded once, reused the second time
    assert len(embeddings(owner_engine, message)) == 1


def test_classification_results_are_the_same_with_the_embedding_step(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    admin: Admin,  # noqa: F811
) -> None:
    _, account = admin
    by_rule = feed(app_engine, store, account, "gmail_reply_plain")
    by_model = parcel(app_engine, store, account)
    asked: list[object] = []

    def answer(*args: object) -> str:
        asked.append(args)
        return PARCEL_ANSWER

    classify(app_engine, store, get_client(fake=FakeBackend(answer)), CountingEmbedder())
    rule_row, model_row = row(owner_engine, by_rule), row(owner_engine, by_model)
    assert rule_row.method == "rule" and rule_row.topic != "Delivery"
    assert (model_row.method, model_row.topic, model_row.intent) == (
        "llm",
        "Delivery",
        "DELIVERY_ISSUE",
    )
    assert len(asked) >= 1  # the model was still asked for the mail rules could not settle
    assert len(embeddings(owner_engine, by_rule)) == 1  # every classified mail gets one


def test_an_embedder_outage_does_not_fail_the_classification(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    admin: Admin,  # noqa: F811
) -> None:
    _, account = admin
    message = parcel(app_engine, store, account)
    classify(
        app_engine, store, get_client(fake=FakeBackend(lambda *_: PARCEL_ANSWER)), DownEmbedder()
    )
    assert row(owner_engine, message).topic == "Delivery"
    assert embeddings(owner_engine, message) == []
    with owner_engine.connect() as c:
        dead = c.execute(
            text("select count(*) from jobs where status = 'dead' and tenant_id = :t"),
            {"t": admin[0].tenant_id},
        ).scalar_one()
        assert dead == 0
        failed = c.execute(
            text(
                "select count(*) from jobs where kind = 'classify' and tenant_id = :t"
                " and status <> 'done'"
            ),
            {"t": admin[0].tenant_id},
        ).scalar_one()
    assert failed == 0


def test_no_mail_text_reaches_the_embedding_row_or_the_logs(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    admin: Admin,  # noqa: F811
    caplog: pytest.LogCaptureFixture,
) -> None:
    _, account = admin
    caplog.set_level(logging.DEBUG)
    message = parcel(app_engine, store, account, body=f"\r\n{MARKER_PHRASE}\r\n")
    classify(
        app_engine,
        store,
        get_client(fake=FakeBackend(lambda *_: PARCEL_ANSWER)),
        CountingEmbedder(),
    )
    with owner_engine.connect() as c:
        columns = set(
            c.execute(
                text(
                    "select column_name from information_schema.columns"
                    " where table_name = 'email_embeddings'"
                )
            ).scalars()
        )
        dumped = c.execute(
            text("select e::text from email_embeddings e where message_id = :m"), {"m": message}
        ).scalar_one()
    assert columns == {"message_id", "tenant_id", "model", "embedding", "created_at"}
    assert MARKER_PHRASE not in dumped
    assert MARKER_PHRASE not in caplog.text


def test_embed_message_returns_the_stored_vector_and_embeds_once(
    app_engine: Engine,
    owner_engine: Engine,
    admin: Admin,  # noqa: F811
) -> None:
    person, _ = admin
    message = add_message(
        owner_engine, person.tenant_id, add_account(owner_engine, person.tenant_id)
    )
    embedder = CountingEmbedder()
    with tenant_session(app_engine, person.tenant_id) as session:
        first = embed_message(session, embedder, person.tenant_id, message, "invented words")
    with tenant_session(app_engine, person.tenant_id) as session:
        again = embed_message(session, embedder, person.tenant_id, message, "invented words")
    assert len(first) == 1024 and len(embedder.calls) == 1
    assert pytest.approx(first, abs=1e-4) == again
    assert len(embeddings(owner_engine, message)) == 1


def test_embed_message_truncates_long_text_before_embedding(
    app_engine: Engine,
    owner_engine: Engine,
    admin: Admin,  # noqa: F811
) -> None:
    person, _ = admin
    message = add_message(
        owner_engine, person.tenant_id, add_account(owner_engine, person.tenant_id)
    )
    embedder = CountingEmbedder()
    with tenant_session(app_engine, person.tenant_id) as session:
        embed_message(session, embedder, person.tenant_id, message, "w " * (MAX_TEXT_CHARS * 2))
    assert len(embedder.calls[0][0]) <= MAX_TEXT_CHARS


def test_deleting_the_message_deletes_its_embedding(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    admin: Admin,  # noqa: F811
) -> None:
    _, account = admin
    message = parcel(app_engine, store, account)
    classify(
        app_engine,
        store,
        get_client(fake=FakeBackend(lambda *_: PARCEL_ANSWER)),
        CountingEmbedder(),
    )
    assert len(embeddings(owner_engine, message)) == 1
    with owner_engine.begin() as c:
        c.execute(text("delete from inbound_messages where id = :m"), {"m": message})
    assert embeddings(owner_engine, message) == []


def test_the_retention_purge_takes_the_embedding_with_the_mail(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    admin: Admin,  # noqa: F811
) -> None:
    person, account = admin
    message = parcel(app_engine, store, account)
    classify(
        app_engine,
        store,
        get_client(fake=FakeBackend(lambda *_: PARCEL_ANSWER)),
        CountingEmbedder(),
    )
    with owner_engine.begin() as c:
        c.execute(
            text(
                "update inbound_messages set received_at = now() - interval '91 days' where id = :m"
            ),
            {"m": message},
        )
    purge_tenant(app_engine, store, person.tenant_id, 90)
    assert embeddings(owner_engine, message) == []
