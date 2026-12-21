"""PR 2: `tenant_settings` (kill switch, retention, send cap) is private to its tenant (RLS).

The API-level check is in tests/integration/test_settings_api.py. A row of another tenant can be
neither read nor changed, and a session with no tenant set sees nothing.
"""

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from uuid import UUID

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError

from tests.integration.conftest import make_person  # noqa: F401  (pytest fixture, requested by name below)
from tests.integration.helpers import Person
from zyrox.common.db import tenant_session


@dataclass(frozen=True)
class Two:
    a: UUID
    b: UUID


@pytest.fixture
def two(make_person: Callable[..., Person], owner_engine: Engine) -> Iterator[Two]:  # noqa: F811  (the parameter re-uses the imported fixture name on purpose)
    one, other = make_person(role="admin"), make_person(role="admin")
    with owner_engine.begin() as c:
        for person, paused, days in ((one, True, 30), (other, False, 90)):
            c.execute(
                text(
                    "insert into tenant_settings (tenant_id, auto_reply_paused, retention_days)"
                    " values (:t, :p, :d)"
                ),
                {"t": person.tenant_id, "p": paused, "d": days},
            )
    yield Two(one.tenant_id, other.tenant_id)


def test_each_tenant_reads_only_its_own_settings(app_engine: Engine, two: Two) -> None:
    with tenant_session(app_engine, two.a) as s:
        rows = list(s.execute(text("select tenant_id, auto_reply_paused from tenant_settings")))
    assert [(r.tenant_id, r.auto_reply_paused) for r in rows] == [(two.a, True)]
    with tenant_session(app_engine, two.b) as s:
        rows = list(s.execute(text("select tenant_id, auto_reply_paused from tenant_settings")))
    assert [(r.tenant_id, r.auto_reply_paused) for r in rows] == [(two.b, False)]


def test_a_session_with_no_tenant_sees_no_settings(app_engine: Engine, two: Two) -> None:
    with app_engine.connect() as c:
        assert list(c.execute(text("select 1 from tenant_settings"))) == []


def test_one_tenant_cannot_change_anothers_kill_switch(
    app_engine: Engine, owner_engine: Engine, two: Two
) -> None:
    with tenant_session(app_engine, two.a) as s:
        result = s.execute(
            text("update tenant_settings set auto_reply_paused = true where tenant_id = :t"),
            {"t": two.b},
        )
        assert result.rowcount == 0  # type: ignore[attr-defined]  # stubs: Result has no rowcount; it is a CursorResult at run time
    with owner_engine.connect() as c:
        paused = c.execute(
            text("select auto_reply_paused from tenant_settings where tenant_id = :t"),
            {"t": two.b},
        ).scalar_one()
    assert paused is False


def test_one_tenant_cannot_change_anothers_retention_or_cap(
    app_engine: Engine, owner_engine: Engine, two: Two
) -> None:
    with tenant_session(app_engine, two.a) as s:
        result = s.execute(
            text(
                "update tenant_settings set retention_days = 7, max_auto_replies_per_hour = 0"
                " where tenant_id = :t"
            ),
            {"t": two.b},
        )
        assert result.rowcount == 0  # type: ignore[attr-defined]  # stubs: Result has no rowcount; it is a CursorResult at run time
    with owner_engine.connect() as c:
        row = c.execute(
            text(
                "select retention_days, max_auto_replies_per_hour from tenant_settings"
                " where tenant_id = :t"
            ),
            {"t": two.b},
        ).one()
    assert (row.retention_days, row.max_auto_replies_per_hour) == (90, 600)


def test_one_tenant_cannot_write_a_settings_row_for_another(app_engine: Engine, two: Two) -> None:
    with pytest.raises(DBAPIError), tenant_session(app_engine, two.a) as s:
        s.execute(text("insert into tenant_settings (tenant_id) values (:t)"), {"t": two.b})
