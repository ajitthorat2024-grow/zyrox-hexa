"""SYN-FIX-b: re-queue mail the AI never answered (`--only-unreachable`, `--dry-run`).

Assumed interface (src/zyrox/classify/requeue.py), from the plan:
  find_unreachable(session) -> object with `.model_unavailable` and `.never_classified`, each a
      list of message ids (the session is tenant-scoped; RLS limits it to one tenant);
  requeue(session, tenant_id, *, dry_run=False) -> object with int `.model_unavailable` and
      `.never_classified` counts (how many were / would be queued).
"""

from collections.abc import Callable, Iterator
from uuid import UUID

import pytest
from sqlalchemy import Engine, text

from tests.integration.conftest import make_person  # noqa: F401 (fixture)
from tests.integration.fast_helpers import add_account, add_message
from tests.integration.helpers import Person
from tests.integration.reclassify_helpers import (
    add_good,
    add_job,
    add_unreachable,
    all_jobs_count,
    classify_jobs,
    classify_with_flags,
    clean,
    has_classification,
    rename_tenant,
)
from tests.integration.synthetic_helpers import corrections_of, insert_correction
from zyrox.classify.requeue import find_unreachable, requeue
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
    clean(owner_engine, [person.tenant_id])


def run(app_engine: Engine, tenant: UUID, *, dry_run: bool = False) -> tuple[int, int]:
    with tenant_session(app_engine, tenant) as session:
        result = requeue(session, tenant, dry_run=dry_run)
    return result.model_unavailable, result.never_classified


def test_a_message_the_model_could_not_reach_is_queued_and_its_old_answer_removed(
    app_engine: Engine, owner_engine: Engine, world: World
) -> None:
    message = add_unreachable(owner_engine, world.tenant, world.account)
    assert run(app_engine, world.tenant) == (1, 0)
    assert not has_classification(owner_engine, message)
    assert classify_jobs(owner_engine, message) == ["pending"]


def test_a_classification_with_only_the_unreachable_reason_is_also_selected(
    app_engine: Engine, owner_engine: Engine, world: World
) -> None:
    message = add_message(owner_engine, world.tenant, world.account)
    classify_with_flags(
        owner_engine,
        world.tenant,
        message,
        flags=[],
        reason="The AI model could not be reached",
    )
    assert run(app_engine, world.tenant) == (1, 0)
    assert classify_jobs(owner_engine, message) == ["pending"]


def test_a_message_with_a_good_classification_is_never_touched(
    app_engine: Engine, owner_engine: Engine, world: World
) -> None:
    message = add_good(owner_engine, world.tenant, world.account)
    assert run(app_engine, world.tenant) == (0, 0)
    assert has_classification(owner_engine, message)
    assert classify_jobs(owner_engine, message) == []


def test_a_good_classification_that_needs_a_person_for_another_reason_is_untouched(
    app_engine: Engine, owner_engine: Engine, world: World
) -> None:
    message = add_message(owner_engine, world.tenant, world.account)
    classify_with_flags(
        owner_engine, world.tenant, message, flags=["prompt_injection"], reason="Looks odd"
    )
    assert run(app_engine, world.tenant) == (0, 0)
    assert has_classification(owner_engine, message)


def test_a_message_never_classified_with_no_job_is_queued(
    app_engine: Engine, owner_engine: Engine, world: World
) -> None:
    message = add_message(owner_engine, world.tenant, world.account)
    assert run(app_engine, world.tenant) == (0, 1)
    assert classify_jobs(owner_engine, message) == ["pending"]


def test_a_message_whose_classify_job_is_dead_is_queued_again(
    app_engine: Engine, owner_engine: Engine, world: World
) -> None:
    message = add_message(owner_engine, world.tenant, world.account)
    add_job(owner_engine, world.tenant, message, "dead")
    assert run(app_engine, world.tenant) == (0, 1)
    assert classify_jobs(owner_engine, message, live_only=True) == ["pending"]


@pytest.mark.parametrize("status", ["pending", "running"])
def test_a_message_with_a_live_classify_job_is_not_queued_twice(
    app_engine: Engine, owner_engine: Engine, world: World, status: str
) -> None:
    message = add_message(owner_engine, world.tenant, world.account)
    add_job(owner_engine, world.tenant, message, status)
    assert run(app_engine, world.tenant) == (0, 0)
    assert classify_jobs(owner_engine, message) == [status]


def test_a_live_job_of_another_kind_does_not_count_as_a_classify_job(
    app_engine: Engine, owner_engine: Engine, world: World
) -> None:
    message = add_message(owner_engine, world.tenant, world.account)
    add_job(owner_engine, world.tenant, message, "pending", kind="spam_check")
    assert run(app_engine, world.tenant) == (0, 1)
    assert classify_jobs(owner_engine, message) == ["pending"]


def test_a_message_that_is_not_ready_is_left_alone(
    app_engine: Engine, owner_engine: Engine, world: World
) -> None:
    message = add_message(owner_engine, world.tenant, world.account)
    with owner_engine.begin() as c:
        c.execute(
            text("update inbound_messages set state = 'preprocessed' where id = :m"),
            {"m": message},
        )
    assert run(app_engine, world.tenant) == (0, 0)
    assert classify_jobs(owner_engine, message) == []


def test_a_human_correction_blocks_the_message_even_when_the_model_was_unreachable(
    app_engine: Engine, owner_engine: Engine, world: World
) -> None:
    message = add_unreachable(owner_engine, world.tenant, world.account)
    with owner_engine.connect() as c:
        user = c.execute(
            text("select id from users where tenant_id = :t"), {"t": world.tenant}
        ).scalar_one()
    insert_correction(
        owner_engine, world.tenant, message, source="human", user=user, new_value="Refunds"
    )
    never = add_message(owner_engine, world.tenant, world.account)
    insert_correction(owner_engine, world.tenant, never, source="human", user=user)
    assert run(app_engine, world.tenant) == (0, 0)
    assert has_classification(owner_engine, message)
    assert classify_jobs(owner_engine, message) == []
    assert classify_jobs(owner_engine, never) == []


@pytest.mark.parametrize("source", ["synthetic", "synthetic_eval"])
def test_synthetic_labels_do_not_block_and_are_left_unchanged(
    app_engine: Engine, owner_engine: Engine, world: World, source: str
) -> None:
    message = add_unreachable(owner_engine, world.tenant, world.account)
    insert_correction(owner_engine, world.tenant, message, source=source, user=None)
    before = corrections_of(owner_engine, message)
    assert run(app_engine, world.tenant) == (1, 0)
    assert classify_jobs(owner_engine, message) == ["pending"]
    assert corrections_of(owner_engine, message) == before


def test_synthetic_labels_do_not_block_a_never_classified_message(
    app_engine: Engine, owner_engine: Engine, world: World
) -> None:
    message = add_message(owner_engine, world.tenant, world.account)
    insert_correction(owner_engine, world.tenant, message, source="synthetic", user=None)
    insert_correction(
        owner_engine, world.tenant, message, source="synthetic_eval", user=None, field="intent"
    )
    assert run(app_engine, world.tenant) == (0, 1)
    assert len(corrections_of(owner_engine, message)) == 2


def test_a_mixed_tenant_gives_the_right_counts_and_touches_only_the_unreachable(
    app_engine: Engine, owner_engine: Engine, world: World
) -> None:
    unreachable = [add_unreachable(owner_engine, world.tenant, world.account) for _ in range(3)]
    never = [add_message(owner_engine, world.tenant, world.account) for _ in range(2)]
    good = add_good(owner_engine, world.tenant, world.account)
    assert run(app_engine, world.tenant) == (3, 2)
    for message in (*unreachable, *never):
        assert len(classify_jobs(owner_engine, message, live_only=True)) == 1
    assert has_classification(owner_engine, good)
    assert classify_jobs(owner_engine, good) == []


def test_running_it_twice_queues_nothing_new_before_the_worker_runs(
    app_engine: Engine, owner_engine: Engine, world: World
) -> None:
    unreachable = add_unreachable(owner_engine, world.tenant, world.account)
    never = add_message(owner_engine, world.tenant, world.account)
    assert run(app_engine, world.tenant) == (1, 1)
    jobs = all_jobs_count(owner_engine, world.tenant)
    assert run(app_engine, world.tenant) == (0, 0)
    assert all_jobs_count(owner_engine, world.tenant) == jobs == 2
    assert classify_jobs(owner_engine, unreachable) == ["pending"]
    assert classify_jobs(owner_engine, never) == ["pending"]


def test_running_it_again_after_the_worker_classified_them_queues_nothing(
    app_engine: Engine, owner_engine: Engine, world: World
) -> None:
    message = add_unreachable(owner_engine, world.tenant, world.account)
    assert run(app_engine, world.tenant) == (1, 0)
    # What the worker does: finish the job and store a good answer.
    with owner_engine.begin() as c:
        c.execute(
            text("update jobs set status = 'done' where payload->>'message_id' = :m"),
            {"m": str(message)},
        )
    classify_with_flags(
        owner_engine, world.tenant, message, flags=[], topic="Delivery", needs_person=False
    )
    assert run(app_engine, world.tenant) == (0, 0)
    assert has_classification(owner_engine, message)
    assert classify_jobs(owner_engine, message) == ["done"]


def test_the_old_answer_is_not_deleted_when_the_job_cannot_be_queued(
    app_engine: Engine, owner_engine: Engine, world: World
) -> None:
    # One transaction: if requeue fails half-way nothing is half done. A forced error after the
    # delete must roll the delete back.
    message = add_unreachable(owner_engine, world.tenant, world.account)
    with pytest.raises(RuntimeError), tenant_session(app_engine, world.tenant) as session:
        requeue(session, world.tenant)
        raise RuntimeError("something later in the same transaction failed")
    assert has_classification(owner_engine, message)
    assert classify_jobs(owner_engine, message) == []


def test_a_dry_run_changes_nothing_but_reports_the_counts(
    app_engine: Engine, owner_engine: Engine, world: World
) -> None:
    unreachable = add_unreachable(owner_engine, world.tenant, world.account)
    never = add_message(owner_engine, world.tenant, world.account)
    assert run(app_engine, world.tenant, dry_run=True) == (1, 1)
    assert has_classification(owner_engine, unreachable)
    assert classify_jobs(owner_engine, unreachable) == []
    assert classify_jobs(owner_engine, never) == []
    assert all_jobs_count(owner_engine, world.tenant) == 0


def test_find_unreachable_lists_ids_and_writes_nothing(
    app_engine: Engine, owner_engine: Engine, world: World
) -> None:
    unreachable = add_unreachable(owner_engine, world.tenant, world.account)
    never = add_message(owner_engine, world.tenant, world.account)
    add_good(owner_engine, world.tenant, world.account)
    with tenant_session(app_engine, world.tenant) as session:
        found = find_unreachable(session)
    assert list(found.model_unavailable) == [unreachable]
    assert list(found.never_classified) == [never]
    assert has_classification(owner_engine, unreachable)
    assert all_jobs_count(owner_engine, world.tenant) == 0


def test_another_tenants_mail_is_never_selected_or_changed(
    app_engine: Engine,
    owner_engine: Engine,
    make_person: Callable[..., Person],  # noqa: F811
    world: World,
) -> None:
    other = make_person(role="admin")
    other_account = add_account(owner_engine, other.tenant_id)
    try:
        theirs = add_unreachable(owner_engine, other.tenant_id, other_account)
        theirs_never = add_message(owner_engine, other.tenant_id, other_account)
        mine = add_unreachable(owner_engine, world.tenant, world.account)
        assert run(app_engine, world.tenant) == (1, 0)
        assert has_classification(owner_engine, theirs)
        assert classify_jobs(owner_engine, theirs) == []
        assert classify_jobs(owner_engine, theirs_never) == []
        assert classify_jobs(owner_engine, mine) == ["pending"]
    finally:
        clean(owner_engine, [other.tenant_id])


# ---- the command line -------------------------------------------------------------------------


def test_the_command_with_the_flag_queues_by_tenant_name_and_prints_counts_only(
    app_engine: Engine,
    owner_engine: Engine,
    world: World,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from scripts.reclassify import main

    name = rename_tenant(owner_engine, world.tenant)
    unreachable = add_unreachable(owner_engine, world.tenant, world.account)
    never = add_message(owner_engine, world.tenant, world.account)
    good = add_good(owner_engine, world.tenant, world.account)
    insert_correction(owner_engine, world.tenant, never, source="synthetic", user=None)
    assert main(["--tenant", name, "--only-unreachable"]) == 0
    out = capsys.readouterr().out
    assert "queued 2" in out
    assert "1 were model-unavailable" in out
    assert "1 never classified" in out
    assert "@" not in out
    assert str(unreachable) not in out
    assert classify_jobs(owner_engine, unreachable) == ["pending"]
    assert classify_jobs(owner_engine, never) == ["pending"]
    assert has_classification(owner_engine, good)
    assert main(["--tenant", name, "--only-unreachable"]) == 0
    assert "queued 0" in capsys.readouterr().out
    assert all_jobs_count(owner_engine, world.tenant) == 2


def test_the_command_dry_run_writes_nothing_and_prints_counts_only(
    owner_engine: Engine, world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    from scripts.reclassify import main

    name = rename_tenant(owner_engine, world.tenant)
    unreachable = add_unreachable(owner_engine, world.tenant, world.account)
    add_message(owner_engine, world.tenant, world.account)
    assert main(["--tenant", name, "--only-unreachable", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "1 were model-unavailable" in out
    assert "1 never classified" in out
    assert "@" not in out
    assert has_classification(owner_engine, unreachable)
    assert all_jobs_count(owner_engine, world.tenant) == 0


def test_the_command_refuses_outside_local(
    owner_engine: Engine,
    world: World,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    import scripts.reclassify as tool

    class Staging:
        environment = "staging"

    monkeypatch.setattr(tool, "get_settings", lambda: Staging())
    name = rename_tenant(owner_engine, world.tenant)
    message = add_unreachable(owner_engine, world.tenant, world.account)
    assert tool.main(["--tenant", name, "--only-unreachable", "--dry-run"]) == 1
    assert classify_jobs(owner_engine, message) == []
    assert has_classification(owner_engine, message)


def test_without_the_flag_the_old_behaviour_is_unchanged(
    owner_engine: Engine, world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    from scripts.reclassify import main

    name = rename_tenant(owner_engine, world.tenant)
    plain = add_good(owner_engine, world.tenant, world.account)
    labelled = add_good(owner_engine, world.tenant, world.account)
    insert_correction(owner_engine, world.tenant, labelled, source="synthetic", user=None)
    assert main(["--tenant", name]) == 0
    # Old rule: any correction (even a synthetic label) protects the message; others are re-queued.
    assert not has_classification(owner_engine, plain)
    assert classify_jobs(owner_engine, plain) == ["pending"]
    assert has_classification(owner_engine, labelled)
    assert classify_jobs(owner_engine, labelled) == []
    assert "queued 1" in capsys.readouterr().out
