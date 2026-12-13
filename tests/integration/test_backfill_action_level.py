"""CLS-FIX-b: fill the blank action level on old phrase-rule rows (`backfill_action_level`).

Assumed interface (src/zyrox/classify/backfill.py):
  backfill_action_level(session, *, dry_run=False) -> object with int `.updated`
  (the session is tenant-scoped; RLS limits it to one tenant).
Assumed audit action: "classification.backfilled" (plan), one row per real run with updated > 0,
detail holds counts only.
CLI: `python -m scripts.backfill_action_level --tenant NAME [--dry-run]`, main(argv) -> int.
"""

from collections.abc import Callable, Iterator
from uuid import UUID

import pytest
from sqlalchemy import Engine, text

from tests.integration.backfill_helpers import (
    add_rule_row,
    backfill_events,
    clean_backfill,
    level_of,
    snapshot,
)
from tests.integration.conftest import make_person  # noqa: F401 (fixture)
from tests.integration.fast_helpers import add_account
from tests.integration.helpers import Person
from tests.integration.reclassify_helpers import rename_tenant
from tests.integration.synthetic_helpers import insert_correction
from zyrox.classify.backfill import backfill_action_level
from zyrox.common.db import tenant_session


class World:
    def __init__(self, person: Person, account: UUID) -> None:
        self.tenant = person.tenant_id
        self.account = account


@pytest.fixture
def world(make_person: Callable[..., Person], owner_engine: Engine) -> Iterator[World]:  # noqa: F811
    person = make_person(role="admin")
    account = add_account(owner_engine, person.tenant_id)
    yield World(person, account)
    clean_backfill(owner_engine, [person.tenant_id])


def run(app_engine: Engine, tenant: UUID, *, dry_run: bool = False) -> int:
    with tenant_session(app_engine, tenant) as session:
        return int(backfill_action_level(session, dry_run=dry_run).updated)


def test_a_blank_level_on_a_rule_row_is_filled_and_counted(
    app_engine: Engine, owner_engine: Engine, world: World
) -> None:
    blank = add_rule_row(owner_engine, world.tenant, world.account, level=None)
    other = add_rule_row(
        owner_engine, world.tenant, world.account, topic="Orders", intent="ORDER_STATUS"
    )
    assert run(app_engine, world.tenant) == 2
    assert level_of(owner_engine, blank) == "action_needed"
    assert level_of(owner_engine, other) == "action_needed"


def test_topic_intent_confidence_method_reason_and_flags_never_change(
    app_engine: Engine, owner_engine: Engine, world: World
) -> None:
    message = add_rule_row(
        owner_engine, world.tenant, world.account, topic="Billing", intent="INVOICE_REQUEST"
    )
    before = snapshot(owner_engine, message)
    assert run(app_engine, world.tenant) == 1
    assert snapshot(owner_engine, message) == before


def test_a_level_already_set_is_left_alone(
    app_engine: Engine, owner_engine: Engine, world: World
) -> None:
    message = add_rule_row(owner_engine, world.tenant, world.account, level="info_only")
    assert run(app_engine, world.tenant) == 0
    assert level_of(owner_engine, message) == "info_only"


@pytest.mark.parametrize("method", ["llm", "ml"])
def test_llm_and_ml_rows_are_never_touched(
    app_engine: Engine, owner_engine: Engine, world: World, method: str
) -> None:
    message = add_rule_row(owner_engine, world.tenant, world.account, method=method)
    assert run(app_engine, world.tenant) == 0
    assert level_of(owner_engine, message) is None


def test_a_needs_person_row_is_never_touched(
    app_engine: Engine, owner_engine: Engine, world: World
) -> None:
    message = add_rule_row(owner_engine, world.tenant, world.account, needs_person=True)
    assert run(app_engine, world.tenant) == 0
    assert level_of(owner_engine, message) is None


def test_a_rule_row_with_another_reason_is_never_touched(
    app_engine: Engine, owner_engine: Engine, world: World
) -> None:
    # The needs-person fallbacks are method 'rule' too; only phrase matches are filled.
    message = add_rule_row(
        owner_engine, world.tenant, world.account, reason="The AI gave no usable answer"
    )
    assert run(app_engine, world.tenant) == 0
    assert level_of(owner_engine, message) is None


def test_a_human_correction_blocks_the_message(
    app_engine: Engine, owner_engine: Engine, world: World
) -> None:
    corrected = add_rule_row(owner_engine, world.tenant, world.account)
    with owner_engine.connect() as c:
        user = c.execute(
            text("select id from users where tenant_id = :t"), {"t": world.tenant}
        ).scalar_one()
    insert_correction(
        owner_engine, world.tenant, corrected, source="human", user=user, new_value="Orders"
    )
    plain = add_rule_row(owner_engine, world.tenant, world.account)
    assert run(app_engine, world.tenant) == 1
    assert level_of(owner_engine, corrected) is None
    assert level_of(owner_engine, plain) == "action_needed"


@pytest.mark.parametrize("source", ["synthetic", "synthetic_eval"])
def test_synthetic_labels_do_not_block_the_backfill(
    app_engine: Engine, owner_engine: Engine, world: World, source: str
) -> None:
    message = add_rule_row(owner_engine, world.tenant, world.account)
    insert_correction(owner_engine, world.tenant, message, source=source, user=None)
    assert run(app_engine, world.tenant) == 1
    assert level_of(owner_engine, message) == "action_needed"


def test_running_it_twice_updates_nothing_the_second_time(
    app_engine: Engine, owner_engine: Engine, world: World
) -> None:
    for _ in range(3):
        add_rule_row(owner_engine, world.tenant, world.account)
    assert run(app_engine, world.tenant) == 3
    assert run(app_engine, world.tenant) == 0


def test_a_dry_run_reports_the_count_and_writes_nothing(
    app_engine: Engine, owner_engine: Engine, world: World
) -> None:
    message = add_rule_row(owner_engine, world.tenant, world.account)
    other = add_rule_row(owner_engine, world.tenant, world.account)
    assert run(app_engine, world.tenant, dry_run=True) == 2
    assert level_of(owner_engine, message) is None
    assert level_of(owner_engine, other) is None
    assert backfill_events(owner_engine, world.tenant) == []
    assert run(app_engine, world.tenant) == 2  # the real run still finds them


def test_a_real_run_writes_one_audit_event_with_counts_only(
    app_engine: Engine, owner_engine: Engine, world: World
) -> None:
    for _ in range(3):
        add_rule_row(owner_engine, world.tenant, world.account)
    assert run(app_engine, world.tenant) == 3
    events = backfill_events(owner_engine, world.tenant)
    assert len(events) == 1
    action, result, detail = events[0]
    assert action == "classification.backfilled"
    assert result == "ok"
    assert detail["updated"] == 3
    assert all(isinstance(v, int) for v in detail.values())  # counts only, no text


def test_a_run_that_updates_nothing_writes_no_audit_event(
    app_engine: Engine, owner_engine: Engine, world: World
) -> None:
    add_rule_row(owner_engine, world.tenant, world.account, level="action_needed")
    assert run(app_engine, world.tenant) == 0
    assert backfill_events(owner_engine, world.tenant) == []


def test_a_second_run_writes_no_second_audit_event(
    app_engine: Engine, owner_engine: Engine, world: World
) -> None:
    add_rule_row(owner_engine, world.tenant, world.account)
    run(app_engine, world.tenant)
    run(app_engine, world.tenant)
    assert len(backfill_events(owner_engine, world.tenant)) == 1


def test_an_empty_tenant_updates_nothing(app_engine: Engine, world: World) -> None:
    assert run(app_engine, world.tenant) == 0


# ---- the command line -------------------------------------------------------------------------


def test_the_command_fills_the_level_prints_counts_only_and_is_idempotent(
    owner_engine: Engine, world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    from scripts.backfill_action_level import main

    name = rename_tenant(owner_engine, world.tenant)
    message = add_rule_row(owner_engine, world.tenant, world.account)
    add_rule_row(owner_engine, world.tenant, world.account)
    assert main(["--tenant", name]) == 0
    out = capsys.readouterr().out
    assert "updated 2" in out
    assert "@" not in out
    assert str(message) not in out
    assert level_of(owner_engine, message) == "action_needed"
    assert main(["--tenant", name]) == 0
    assert "updated 0" in capsys.readouterr().out


def test_the_command_dry_run_says_would_update_and_writes_nothing(
    owner_engine: Engine, world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    from scripts.backfill_action_level import main

    name = rename_tenant(owner_engine, world.tenant)
    message = add_rule_row(owner_engine, world.tenant, world.account)
    assert main(["--tenant", name, "--dry-run"]) == 0
    assert "would update 1" in capsys.readouterr().out
    assert level_of(owner_engine, message) is None
    assert backfill_events(owner_engine, world.tenant) == []


def test_the_command_for_an_unknown_tenant_fails_with_no_such_tenant(
    owner_engine: Engine, capsys: pytest.CaptureFixture[str]
) -> None:
    from scripts.backfill_action_level import main

    assert main(["--tenant", "Nobody Co 0000"]) == 1
    captured = capsys.readouterr()
    assert "No such tenant" in captured.err


def test_the_command_refuses_outside_local(
    owner_engine: Engine,
    world: World,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import scripts.backfill_action_level as tool

    class Staging:
        environment = "staging"

    monkeypatch.setattr(tool, "get_settings", lambda: Staging())
    name = rename_tenant(owner_engine, world.tenant)
    message = add_rule_row(owner_engine, world.tenant, world.account)
    assert tool.main(["--tenant", name]) == 1
    assert level_of(owner_engine, message) is None
