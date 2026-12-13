"""CLS-FIX-b: the action-level backfill run as one tenant never reads or changes another's rows.

No new table, so this covers the helper itself: the tenant session (RLS) is the only reach.
Interface as in tests/integration/test_backfill_action_level.py.
"""

from collections.abc import Callable, Iterator

import pytest
from sqlalchemy import Engine

from tests.integration.backfill_helpers import (
    add_rule_row,
    backfill_events,
    clean_backfill,
    level_of,
)
from tests.integration.conftest import make_person  # noqa: F401 (fixture)
from tests.integration.fast_helpers import add_account
from tests.integration.helpers import Person
from tests.integration.reclassify_helpers import rename_tenant
from zyrox.classify.backfill import backfill_action_level
from zyrox.common.db import tenant_session


@pytest.fixture
def two(
    make_person: Callable[..., Person],  # noqa: F811
    owner_engine: Engine,
) -> Iterator[tuple[Person, Person]]:
    a, b = make_person(role="admin"), make_person(role="admin")
    yield a, b
    clean_backfill(owner_engine, [a.tenant_id, b.tenant_id])


def test_backfill_as_tenant_b_never_touches_tenant_a(
    app_engine: Engine, owner_engine: Engine, two: tuple[Person, Person]
) -> None:
    a, b = two
    mail_a = add_rule_row(owner_engine, a.tenant_id, add_account(owner_engine, a.tenant_id))
    mail_b = add_rule_row(owner_engine, b.tenant_id, add_account(owner_engine, b.tenant_id))
    with tenant_session(app_engine, b.tenant_id) as session:
        assert backfill_action_level(session).updated == 1
    assert level_of(owner_engine, mail_b) == "action_needed"
    assert level_of(owner_engine, mail_a) is None
    assert backfill_events(owner_engine, a.tenant_id) == []
    assert len(backfill_events(owner_engine, b.tenant_id)) == 1


def test_a_dry_run_as_tenant_b_does_not_count_tenant_a(
    app_engine: Engine, owner_engine: Engine, two: tuple[Person, Person]
) -> None:
    a, b = two
    for _ in range(2):
        add_rule_row(owner_engine, a.tenant_id, add_account(owner_engine, a.tenant_id))
    with tenant_session(app_engine, b.tenant_id) as session:
        assert backfill_action_level(session, dry_run=True).updated == 0


def test_the_command_for_tenant_b_leaves_tenant_a_untouched(
    owner_engine: Engine,
    two: tuple[Person, Person],
    capsys: pytest.CaptureFixture[str],
) -> None:
    from scripts.backfill_action_level import main

    a, b = two
    mail_a = add_rule_row(owner_engine, a.tenant_id, add_account(owner_engine, a.tenant_id))
    mail_b = add_rule_row(owner_engine, b.tenant_id, add_account(owner_engine, b.tenant_id))
    name_b = rename_tenant(owner_engine, b.tenant_id)
    assert main(["--tenant", name_b]) == 0
    assert "updated 1" in capsys.readouterr().out
    assert level_of(owner_engine, mail_b) == "action_needed"
    assert level_of(owner_engine, mail_a) is None
