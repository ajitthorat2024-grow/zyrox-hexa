"""SYN-FIX-c: respam run as one tenant never reads or changes another tenant's mail (ADR-0021).

No new table, so this covers the helper itself: the tenant session (RLS) must be the only reach.
Interface as in tests/integration/test_respam.py.
"""

from collections.abc import Callable, Iterator

import pytest
from sqlalchemy import Engine, text

from tests.integration.conftest import make_person, store  # noqa: F401 (fixtures)
from tests.integration.helpers import Person
from tests.integration.reclassify_helpers import classify_jobs, rename_tenant
from tests.integration.respam_helpers import (
    account_ref,
    clean_up,
    seed_ready,
    spam_mail,
    state_of,
    verdicts_of,
)
from zyrox.common.db import tenant_session
from zyrox.common.storage import ObjectStore
from zyrox.spam.respam import respam


@pytest.fixture
def two(
    make_person: Callable[..., Person],  # noqa: F811
    owner_engine: Engine,
) -> Iterator[tuple[Person, Person]]:
    a, b = make_person(role="admin"), make_person(role="admin")
    yield a, b
    clean_up(owner_engine, [a.tenant_id, b.tenant_id])


def test_respam_as_tenant_b_never_touches_tenant_a(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,  # noqa: F811
    two: tuple[Person, Person],
) -> None:
    a, b = two
    mail_a = seed_ready(
        app_engine, owner_engine, store, account_ref(owner_engine, a.tenant_id), spam_mail(0)
    )
    mail_b = seed_ready(
        app_engine, owner_engine, store, account_ref(owner_engine, b.tenant_id), spam_mail(1)
    )
    with tenant_session(app_engine, b.tenant_id) as session:
        assert respam(session, store, b.tenant_id).moved == 1
    assert state_of(owner_engine, mail_b) == "spam"
    assert state_of(owner_engine, mail_a) == "ready"
    assert verdicts_of(owner_engine, mail_a) == []
    assert classify_jobs(owner_engine, mail_a) == ["pending"]
    with owner_engine.connect() as c:
        assert (
            c.execute(
                text("select count(*) from spam_verdicts where tenant_id = :t"), {"t": a.tenant_id}
            ).scalar_one()
            == 0
        )


def test_respam_given_the_wrong_tenant_id_still_cannot_reach_the_session_tenants_mail(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,  # noqa: F811
    two: tuple[Person, Person],
) -> None:
    # RLS decides, not the argument: a session scoped to B finds none of A's mail.
    a, b = two
    mail_a = seed_ready(
        app_engine, owner_engine, store, account_ref(owner_engine, a.tenant_id), spam_mail(0)
    )
    with tenant_session(app_engine, b.tenant_id) as session:
        assert respam(session, store, a.tenant_id).moved == 0
    assert state_of(owner_engine, mail_a) == "ready"
    assert verdicts_of(owner_engine, mail_a) == []


def test_the_command_for_tenant_b_leaves_tenant_a_untouched(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,  # noqa: F811
    two: tuple[Person, Person],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    import scripts.respam as tool

    a, b = two
    monkeypatch.setattr(tool, "open_store", lambda: store)
    mail_a = seed_ready(
        app_engine, owner_engine, store, account_ref(owner_engine, a.tenant_id), spam_mail(0)
    )
    mail_b = seed_ready(
        app_engine, owner_engine, store, account_ref(owner_engine, b.tenant_id), spam_mail(1)
    )
    name_b = rename_tenant(owner_engine, b.tenant_id)
    assert tool.main(["--tenant", name_b]) == 0
    assert "moved 1" in capsys.readouterr().out
    assert state_of(owner_engine, mail_b) == "spam"
    assert state_of(owner_engine, mail_a) == "ready"
