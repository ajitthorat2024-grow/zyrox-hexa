"""M4.4b follow-ups: no DB session is held while embedding, and a failure never fails the job."""

import logging
from uuid import UUID

import pytest
from sqlalchemy import Engine, text

from tests.integration.fast_helpers import add_account, add_message
from tests.integration.fast_route_helpers import (
    SECRET_WORDS,
    CountingEmbedder,
    DownEmbedder,
)
from tests.integration.test_classify import Admin, admin  # noqa: F401 (fixture)
from zyrox.classify.fast import ensure_vector, save_vector, stored_vector
from zyrox.common.db import tenant_session


@pytest.fixture
def message(owner_engine: Engine, admin: Admin) -> UUID:  # noqa: F811
    tenant = admin[0].tenant_id
    return add_message(owner_engine, tenant, add_account(owner_engine, tenant))


def count(owner: Engine, message: UUID) -> int:
    with owner.connect() as c:
        return int(
            c.execute(
                text("select count(*) from email_embeddings where message_id = :m"), {"m": message}
            ).scalar_one()
        )


def test_the_embedder_is_called_while_no_database_connection_is_held(
    app_engine: Engine,
    admin: Admin,  # noqa: F811
    message: UUID,
) -> None:
    baseline = app_engine.pool.checkedout()  # type: ignore[attr-defined]
    seen: list[int] = []

    class Spy(CountingEmbedder):
        def embed(self, texts: list[str]) -> list[list[float]]:
            seen.append(app_engine.pool.checkedout())  # type: ignore[attr-defined]
            return super().embed(texts)

    vector = ensure_vector(app_engine, Spy(), admin[0].tenant_id, message, "invented words")
    assert vector is not None and len(vector) == 1024
    assert seen == [baseline]  # nothing was checked out while the model ran
    assert app_engine.pool.checkedout() == baseline  # type: ignore[attr-defined]


def test_ensure_vector_saves_the_vector_and_the_second_call_does_not_embed_again(
    app_engine: Engine,
    owner_engine: Engine,
    admin: Admin,  # noqa: F811
    message: UUID,
) -> None:
    embedder = CountingEmbedder()
    first = ensure_vector(app_engine, embedder, admin[0].tenant_id, message, "invented words")
    again = ensure_vector(app_engine, embedder, admin[0].tenant_id, message, "invented words")
    assert first is not None and again is not None
    assert len(embedder.calls) == 1
    assert again == pytest.approx(first, abs=1e-4)
    assert count(owner_engine, message) == 1


def test_an_embedder_failure_returns_none_stores_nothing_and_logs_the_class_only(
    app_engine: Engine,
    owner_engine: Engine,
    admin: Admin,  # noqa: F811
    message: UUID,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    assert ensure_vector(app_engine, DownEmbedder(), admin[0].tenant_id, message, "words") is None
    assert count(owner_engine, message) == 0
    assert "LlmUnavailable" in caplog.text
    assert SECRET_WORDS not in caplog.text


def test_a_stored_vector_is_found_and_a_missing_one_is_none(
    app_engine: Engine,
    admin: Admin,  # noqa: F811
    message: UUID,
) -> None:
    tenant = admin[0].tenant_id
    embedder = CountingEmbedder()
    with tenant_session(app_engine, tenant) as session:
        assert stored_vector(session, message) is None
    ensure_vector(app_engine, embedder, tenant, message, "invented words")
    with tenant_session(app_engine, tenant) as session:
        found = stored_vector(session, message)
    assert found is not None and len(found) == 1024


def test_saving_the_same_vector_twice_is_harmless(
    app_engine: Engine,
    owner_engine: Engine,
    admin: Admin,  # noqa: F811
    message: UUID,
) -> None:
    tenant = admin[0].tenant_id
    vector = [0.1] * 1024
    for _ in range(2):
        with tenant_session(app_engine, tenant) as session:
            save_vector(session, CountingEmbedder(), tenant, message, vector)
    assert count(owner_engine, message) == 1


def test_the_vector_helpers_leave_no_connection_checked_out(
    app_engine: Engine,
    admin: Admin,  # noqa: F811
    message: UUID,
) -> None:
    baseline = app_engine.pool.checkedout()  # type: ignore[attr-defined]
    ensure_vector(app_engine, DownEmbedder(), admin[0].tenant_id, message, "words")
    ensure_vector(app_engine, CountingEmbedder(), admin[0].tenant_id, message, "words")
    assert app_engine.pool.checkedout() == baseline  # type: ignore[attr-defined]
