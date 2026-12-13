"""CLS-FIX-c: `--prompt-affected --wrong-only` re-queues LLM-tier mail whose topic is wrong.

Assumed interface (src/zyrox/classify/requeue.py), mirroring find_unreachable / requeue:
  find_wrong(session) -> object with `.wrong`, a list of message ids (tenant-scoped, no writes);
  requeue_wrong(session, tenant_id, *, dry_run=False) -> object with int `.queued` (how many were,
      or with dry_run would be, queued).
"Wrong" = ready message, stored classification method 'llm', topic differs from the newest
synthetic ('synthetic' / 'synthetic_eval') topic label's new_value, no human correction, no
pending/running classify job.
"""

from collections.abc import Callable, Iterator
from uuid import UUID

import pytest
from sqlalchemy import Engine

from tests.integration.conftest import make_person  # noqa: F401 (fixture)
from tests.integration.fast_helpers import add_account, user_of
from tests.integration.helpers import Person
from tests.integration.reclassify_helpers import (
    add_job,
    all_jobs_count,
    classify_jobs,
    clean,
    has_classification,
    rename_tenant,
)
from tests.integration.wrong_helpers import add_classified, add_label, topic_of
from zyrox.classify.requeue import find_wrong, requeue_wrong
from zyrox.common.db import tenant_session


class World:
    def __init__(self, person: Person, account: UUID) -> None:
        self.tenant = person.tenant_id
        self.account = account
        self.person = person


@pytest.fixture
def world(make_person: Callable[..., Person], owner_engine: Engine) -> Iterator[World]:  # noqa: F811
    person = make_person(role="admin")
    account = add_account(owner_engine, person.tenant_id)
    yield World(person, account)
    clean(owner_engine, [person.tenant_id])


def run(app_engine: Engine, tenant: UUID, *, dry_run: bool = False) -> int:
    with tenant_session(app_engine, tenant) as session:
        return int(requeue_wrong(session, tenant, dry_run=dry_run).queued)


def wrong(
    owner: Engine,
    w: World,
    *,
    topic: str = "Complaints",
    label: str | None = "Delivery",
    method: str = "llm",
    label_source: str = "synthetic",
    state: str = "ready",
) -> UUID:
    return add_classified(
        owner,
        w.tenant,
        w.account,
        topic=topic,
        label=label,
        method=method,
        label_source=label_source,
        state=state,
    )


def test_a_wrong_llm_mail_is_queued_and_its_old_answer_removed(
    app_engine: Engine, owner_engine: Engine, world: World
) -> None:
    message = wrong(owner_engine, world)
    assert run(app_engine, world.tenant) == 1
    assert not has_classification(owner_engine, message)
    assert classify_jobs(owner_engine, message) == ["pending"]


def test_a_mail_whose_topic_already_matches_the_label_is_never_touched(
    app_engine: Engine, owner_engine: Engine, world: World
) -> None:
    message = wrong(owner_engine, world, topic="Delivery", label="Delivery")
    assert run(app_engine, world.tenant) == 0
    assert topic_of(owner_engine, message) == "Delivery"
    assert classify_jobs(owner_engine, message) == []


@pytest.mark.parametrize("method", ["rule", "ml"])
def test_rule_and_ml_tier_rows_are_never_touched_even_when_wrong(
    app_engine: Engine, owner_engine: Engine, world: World, method: str
) -> None:
    message = wrong(owner_engine, world, method=method)
    assert run(app_engine, world.tenant) == 0
    assert has_classification(owner_engine, message)
    assert classify_jobs(owner_engine, message) == []


@pytest.mark.parametrize("source", ["synthetic", "synthetic_eval"])
def test_both_synthetic_label_sources_count_as_ground_truth(
    app_engine: Engine, owner_engine: Engine, world: World, source: str
) -> None:
    message = wrong(owner_engine, world, label_source=source)
    assert run(app_engine, world.tenant) == 1
    assert classify_jobs(owner_engine, message) == ["pending"]


def test_the_newest_synthetic_label_is_the_one_that_decides(
    app_engine: Engine, owner_engine: Engine, world: World
) -> None:
    # Stored topic Complaints. An old label said Delivery, the newest says Complaints: not wrong.
    message = wrong(owner_engine, world, label="Delivery")
    from tests.integration.synthetic_helpers import insert_correction

    insert_correction(
        owner_engine,
        world.tenant,
        message,
        source="synthetic_eval",
        user=None,
        new_value="Complaints",
        when="now() + interval '1 minute'",
    )
    assert run(app_engine, world.tenant) == 0
    assert has_classification(owner_engine, message)


def test_a_message_with_no_label_at_all_is_not_selected(
    app_engine: Engine, owner_engine: Engine, world: World
) -> None:
    message = wrong(owner_engine, world, label=None)
    assert run(app_engine, world.tenant) == 0
    assert has_classification(owner_engine, message)


def test_a_human_correction_blocks_the_message(
    app_engine: Engine, owner_engine: Engine, world: World
) -> None:
    message = wrong(owner_engine, world)
    add_label(
        owner_engine,
        world.tenant,
        message,
        new_value="Refunds",
        source="human",
        user=user_of(owner_engine, world.tenant),
    )
    assert run(app_engine, world.tenant) == 0
    assert has_classification(owner_engine, message)
    assert classify_jobs(owner_engine, message) == []


@pytest.mark.parametrize("status", ["pending", "running"])
def test_a_live_classify_job_blocks_the_message(
    app_engine: Engine, owner_engine: Engine, world: World, status: str
) -> None:
    message = wrong(owner_engine, world)
    add_job(owner_engine, world.tenant, message, status)
    assert run(app_engine, world.tenant) == 0
    assert has_classification(owner_engine, message)
    assert classify_jobs(owner_engine, message) == [status]


def test_a_finished_or_dead_job_does_not_block(
    app_engine: Engine, owner_engine: Engine, world: World
) -> None:
    done, dead = wrong(owner_engine, world), wrong(owner_engine, world)
    add_job(owner_engine, world.tenant, done, "done")
    add_job(owner_engine, world.tenant, dead, "dead")
    assert run(app_engine, world.tenant) == 2
    assert classify_jobs(owner_engine, done, live_only=True) == ["pending"]
    assert classify_jobs(owner_engine, dead, live_only=True) == ["pending"]


@pytest.mark.parametrize("state", ["spam", "quarantined", "preprocessed", "new"])
def test_mail_that_is_not_ready_is_never_touched(
    app_engine: Engine, owner_engine: Engine, world: World, state: str
) -> None:
    message = wrong(owner_engine, world, state=state)
    assert run(app_engine, world.tenant) == 0
    assert has_classification(owner_engine, message)
    assert classify_jobs(owner_engine, message) == []


def test_exactly_one_job_per_message_and_the_dedupe_key_is_the_message_id(
    app_engine: Engine, owner_engine: Engine, world: World
) -> None:
    from sqlalchemy import text

    message = wrong(owner_engine, world)
    run(app_engine, world.tenant)
    with owner_engine.connect() as c:
        rows = c.execute(
            text(
                "select kind, dedupe_key, payload->>'message_id' as m, status from jobs"
                " where tenant_id = :t"
            ),
            {"t": world.tenant},
        ).all()
    assert [(r.kind, r.dedupe_key, r.m, r.status) for r in rows] == [
        ("classify", str(message), str(message), "pending")
    ]


def test_running_it_twice_queues_nothing_the_second_time(
    app_engine: Engine, owner_engine: Engine, world: World
) -> None:
    for _ in range(3):
        wrong(owner_engine, world)
    assert run(app_engine, world.tenant) == 3
    assert run(app_engine, world.tenant) == 0
    assert all_jobs_count(owner_engine, world.tenant) == 3


def test_a_dry_run_writes_nothing_and_reports_the_count(
    app_engine: Engine, owner_engine: Engine, world: World
) -> None:
    message = wrong(owner_engine, world)
    assert run(app_engine, world.tenant, dry_run=True) == 1
    assert has_classification(owner_engine, message)
    assert all_jobs_count(owner_engine, world.tenant) == 0


def test_find_wrong_lists_only_the_wrong_ids_and_writes_nothing(
    app_engine: Engine, owner_engine: Engine, world: World
) -> None:
    bad = wrong(owner_engine, world)
    wrong(owner_engine, world, topic="Delivery", label="Delivery")
    with tenant_session(app_engine, world.tenant) as session:
        found = find_wrong(session)
    assert list(found.wrong) == [bad]
    assert has_classification(owner_engine, bad)
    assert all_jobs_count(owner_engine, world.tenant) == 0


def test_the_old_answer_is_not_deleted_when_the_transaction_fails_later(
    app_engine: Engine, owner_engine: Engine, world: World
) -> None:
    message = wrong(owner_engine, world)
    with pytest.raises(RuntimeError), tenant_session(app_engine, world.tenant) as session:
        requeue_wrong(session, world.tenant)
        raise RuntimeError("later failure in the same transaction")
    assert has_classification(owner_engine, message)
    assert classify_jobs(owner_engine, message) == []


# ---- the command line -------------------------------------------------------------------------


def test_the_command_queues_by_tenant_name_prints_counts_only_and_is_idempotent(
    owner_engine: Engine, world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    from scripts.reclassify import main

    name = rename_tenant(owner_engine, world.tenant)
    bad = wrong(owner_engine, world)
    fine = wrong(owner_engine, world, topic="Delivery", label="Delivery")
    assert main(["--tenant", name, "--prompt-affected", "--wrong-only"]) == 0
    out = capsys.readouterr().out
    assert "queued 1" in out
    assert "@" not in out
    assert str(bad) not in out
    assert classify_jobs(owner_engine, bad) == ["pending"]
    assert has_classification(owner_engine, fine)
    assert main(["--tenant", name, "--prompt-affected", "--wrong-only"]) == 0
    assert "queued 0" in capsys.readouterr().out
    assert all_jobs_count(owner_engine, world.tenant) == 1


def test_the_command_dry_run_writes_nothing_and_says_would_queue(
    owner_engine: Engine, world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    from scripts.reclassify import main

    name = rename_tenant(owner_engine, world.tenant)
    bad = wrong(owner_engine, world)
    assert main(["--tenant", name, "--prompt-affected", "--wrong-only", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "would queue 1" in out
    assert has_classification(owner_engine, bad)
    assert all_jobs_count(owner_engine, world.tenant) == 0


def test_the_command_refuses_outside_local(
    owner_engine: Engine, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    import scripts.reclassify as tool

    class Staging:
        environment = "staging"

    monkeypatch.setattr(tool, "get_settings", lambda: Staging())
    name = rename_tenant(owner_engine, world.tenant)
    message = wrong(owner_engine, world)
    assert tool.main(["--tenant", name, "--prompt-affected", "--wrong-only"]) == 1
    assert has_classification(owner_engine, message)
    assert classify_jobs(owner_engine, message) == []


@pytest.mark.parametrize(
    "flags",
    [
        ["--prompt-affected"],
        ["--prompt-affected", "--only-unreachable", "--wrong-only"],
        ["--prompt-affected", "--only-unreachable"],
        ["--wrong-only"],
    ],
)
def test_wrong_flag_combinations_exit_1_with_a_message_and_change_nothing(
    owner_engine: Engine,
    world: World,
    capsys: pytest.CaptureFixture[str],
    flags: list[str],
) -> None:
    from scripts.reclassify import main

    name = rename_tenant(owner_engine, world.tenant)
    message = wrong(owner_engine, world)
    assert main(["--tenant", name, *flags]) == 1
    captured = capsys.readouterr()
    assert (captured.err + captured.out).strip() != ""
    assert has_classification(owner_engine, message)
    assert all_jobs_count(owner_engine, world.tenant) == 0


def test_the_command_for_an_unknown_tenant_exits_1(
    owner_engine: Engine, capsys: pytest.CaptureFixture[str]
) -> None:
    from scripts.reclassify import main

    assert main(["--tenant", "No Such Tenant Ever", "--prompt-affected", "--wrong-only"]) == 1
