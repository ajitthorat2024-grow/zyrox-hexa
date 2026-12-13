"""SYN-FIX-c: `respam`, the one-off helper that re-runs the content rules on mail already in the
system (ADR-0021 point 9).

Assumed interface:
  zyrox.spam.respam.respam(session, store, tenant_id, *, dry_run=False) -> result with int `.moved`
      (how many were / would be moved to Spam); `session` is a tenant_session (RLS on).
  scripts/respam.py: main(argv) -> int, `--tenant NAME [--dry-run]`; `get_settings()` and
      `open_store() -> ObjectStore` are module-level names (tests replace them); prints counts only,
      `moved N` or, with --dry-run, `would move N`; refuses unless environment == "local".
Eligible: state `ready`, no human correction (synthetic labels allowed), no spam verdict at all
(so a released mail, which keeps its verdict, is never re-stopped).
"""

from collections.abc import Callable, Iterator
from uuid import UUID

import pytest
from sqlalchemy import Engine, text

from tests.integration.fast_helpers import user_of
from tests.integration.helpers import Person
from tests.integration.reclassify_helpers import (
    add_good,
    all_jobs_count,
    classify_jobs,
    classify_with_flags,
    has_classification,
    rename_tenant,
)
from tests.integration.respam_helpers import (
    account_ref,
    clean_up,
    normal_mail,
    seed_ready,
    spam_mail,
    state_of,
    verdicts_of,
)
from tests.integration.synthetic_helpers import insert_correction
from zyrox.common.db import tenant_session
from zyrox.common.storage import ObjectStore
from zyrox.connectors.base import ChannelAccountRef
from zyrox.spam.respam import respam
from zyrox.spam.service import release
from zyrox.synthetic.emails import SyntheticEmail


class World:
    def __init__(self, person: Person, account: ChannelAccountRef) -> None:
        self.person = person
        self.tenant = person.tenant_id
        self.account = account


@pytest.fixture
def world(make_person: Callable[..., Person], owner_engine: Engine) -> Iterator[World]:
    person = make_person(role="admin")
    yield World(person, account_ref(owner_engine, person.tenant_id))
    clean_up(owner_engine, [person.tenant_id])


def moved(app_engine: Engine, store: ObjectStore, tenant: UUID, *, dry_run: bool = False) -> int:
    with tenant_session(app_engine, tenant) as session:
        return int(respam(session, store, tenant, dry_run=dry_run).moved)


def seed(
    app_engine: Engine, owner: Engine, store: ObjectStore, w: World, mail: SyntheticEmail
) -> UUID:
    return seed_ready(app_engine, owner, store, w.account, mail)


def test_a_ready_spam_mail_moves_to_spam_and_loses_its_pending_classify_job(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, world: World
) -> None:
    message = seed(app_engine, owner_engine, store, world, spam_mail(0))
    classify_with_flags(owner_engine, world.tenant, message, flags=[], topic="Other")
    assert classify_jobs(owner_engine, message) == ["pending"]
    assert moved(app_engine, store, world.tenant) == 1
    assert state_of(owner_engine, message) == "spam"
    ((verdict, reason, filters),) = verdicts_of(owner_engine, message)
    assert (verdict, reason) == ("spam", "spam")
    assert len(filters) >= 2 and all(f.startswith("F5:content:") for f in filters)
    assert classify_jobs(owner_engine, message, live_only=True) == []
    assert has_classification(owner_engine, message)  # the old answer stays (ADR-0021)


def test_a_ready_normal_mail_is_left_alone(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, world: World
) -> None:
    message = seed(app_engine, owner_engine, store, world, normal_mail(0))
    assert moved(app_engine, store, world.tenant) == 0
    assert state_of(owner_engine, message) == "ready"
    assert verdicts_of(owner_engine, message) == []
    assert classify_jobs(owner_engine, message) == ["pending"]


def test_a_mixed_batch_moves_only_the_spam(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, world: World
) -> None:
    spam = [seed(app_engine, owner_engine, store, world, spam_mail(i)) for i in range(3)]
    normal = [seed(app_engine, owner_engine, store, world, normal_mail(i)) for i in range(3)]
    count = moved(app_engine, store, world.tenant)
    assert count == sum(state_of(owner_engine, m) == "spam" for m in spam)
    assert count >= 2  # the generator's spam is stopped by the rules (>= 90%)
    assert all(state_of(owner_engine, m) == "ready" for m in normal)


def test_a_mail_a_person_corrected_is_never_moved(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, world: World
) -> None:
    message = seed(app_engine, owner_engine, store, world, spam_mail(0))
    insert_correction(
        owner_engine,
        world.tenant,
        message,
        source="human",
        user=user_of(owner_engine, world.tenant),
    )
    assert moved(app_engine, store, world.tenant) == 0
    assert state_of(owner_engine, message) == "ready"
    assert verdicts_of(owner_engine, message) == []


@pytest.mark.parametrize("source", ["synthetic", "synthetic_eval"])
def test_a_synthetic_label_does_not_protect_a_mail(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, world: World, source: str
) -> None:
    message = seed(app_engine, owner_engine, store, world, spam_mail(0))
    insert_correction(owner_engine, world.tenant, message, source=source, user=None)
    assert moved(app_engine, store, world.tenant) == 1
    assert state_of(owner_engine, message) == "spam"
    with owner_engine.connect() as c:
        kept = c.execute(
            text("select count(*) from corrections where inbound_message_id = :m"),
            {"m": message},
        ).scalar_one()
    assert kept == 1


def test_a_mail_a_person_released_from_spam_is_not_stopped_again(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, world: World
) -> None:
    message = seed(app_engine, owner_engine, store, world, spam_mail(0))
    assert moved(app_engine, store, world.tenant) == 1
    with owner_engine.connect() as c:
        verdict_id = c.execute(
            text("select id from spam_verdicts where inbound_message_id = :m"), {"m": message}
        ).scalar_one()
    user = user_of(owner_engine, world.tenant)
    with tenant_session(app_engine, world.tenant) as session:
        assert release(session, verdict_id, world.tenant, user) == "released"
    assert moved(app_engine, store, world.tenant) == 0
    assert state_of(owner_engine, message) == "ready"
    assert len(verdicts_of(owner_engine, message)) == 1


@pytest.mark.parametrize("state", ["new", "preprocessed", "spam"])
def test_a_mail_that_is_not_ready_is_left_alone(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, world: World, state: str
) -> None:
    message = seed(app_engine, owner_engine, store, world, spam_mail(0))
    with owner_engine.begin() as c:
        c.execute(
            text("update inbound_messages set state = :s where id = :m"), {"s": state, "m": message}
        )
    assert moved(app_engine, store, world.tenant) == 0
    assert state_of(owner_engine, message) == state
    assert verdicts_of(owner_engine, message) == []


def test_running_it_twice_moves_nothing_the_second_time(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, world: World
) -> None:
    message = seed(app_engine, owner_engine, store, world, spam_mail(0))
    assert moved(app_engine, store, world.tenant) == 1
    jobs = all_jobs_count(owner_engine, world.tenant)
    assert moved(app_engine, store, world.tenant) == 0
    assert len(verdicts_of(owner_engine, message)) == 1
    assert all_jobs_count(owner_engine, world.tenant) == jobs


def test_a_dry_run_reports_the_count_and_changes_nothing(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, world: World
) -> None:
    message = seed(app_engine, owner_engine, store, world, spam_mail(0))
    jobs = all_jobs_count(owner_engine, world.tenant)
    assert moved(app_engine, store, world.tenant, dry_run=True) == 1
    assert state_of(owner_engine, message) == "ready"
    assert verdicts_of(owner_engine, message) == []
    assert classify_jobs(owner_engine, message) == ["pending"]
    assert all_jobs_count(owner_engine, world.tenant) == jobs


def test_a_failure_part_way_leaves_the_mail_untouched(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, world: World
) -> None:
    message = seed(app_engine, owner_engine, store, world, spam_mail(0))
    with pytest.raises(RuntimeError), tenant_session(app_engine, world.tenant) as session:
        respam(session, store, world.tenant)
        raise RuntimeError("something later in the same transaction failed")
    assert state_of(owner_engine, message) == "ready"
    assert verdicts_of(owner_engine, message) == []
    assert classify_jobs(owner_engine, message) == ["pending"]


def test_good_classified_mail_with_clean_text_is_not_touched(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, world: World
) -> None:
    # Mail with no stored text (no text_ref) cannot be examined: skipped, not failed.
    message = add_good(owner_engine, world.tenant, world.account.id)
    assert moved(app_engine, store, world.tenant) == 0
    assert state_of(owner_engine, message) == "ready"
    assert has_classification(owner_engine, message)


# ---- the command line ----


def test_the_command_moves_mail_by_tenant_name_and_prints_counts_only(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    world: World,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    import scripts.respam as tool

    monkeypatch.setattr(tool, "open_store", lambda: store)
    name = rename_tenant(owner_engine, world.tenant)
    spam = seed(app_engine, owner_engine, store, world, spam_mail(0))
    normal = seed(app_engine, owner_engine, store, world, normal_mail(0))
    assert tool.main(["--tenant", name]) == 0
    out = capsys.readouterr().out
    assert "moved 1" in out
    assert "@" not in out and str(spam) not in out
    assert state_of(owner_engine, spam) == "spam"
    assert state_of(owner_engine, normal) == "ready"
    assert tool.main(["--tenant", name]) == 0
    assert "moved 0" in capsys.readouterr().out


def test_the_command_dry_run_writes_nothing(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    world: World,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    import scripts.respam as tool

    monkeypatch.setattr(tool, "open_store", lambda: store)
    name = rename_tenant(owner_engine, world.tenant)
    spam = seed(app_engine, owner_engine, store, world, spam_mail(0))
    assert tool.main(["--tenant", name, "--dry-run"]) == 0
    assert "would move 1" in capsys.readouterr().out
    assert state_of(owner_engine, spam) == "ready"
    assert verdicts_of(owner_engine, spam) == []


def test_the_command_refuses_outside_local(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    world: World,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import scripts.respam as tool

    class Staging:
        environment = "staging"

    monkeypatch.setattr(tool, "get_settings", lambda: Staging())
    monkeypatch.setattr(tool, "open_store", lambda: store)
    name = rename_tenant(owner_engine, world.tenant)
    spam = seed(app_engine, owner_engine, store, world, spam_mail(0))
    assert tool.main(["--tenant", name]) == 1
    assert state_of(owner_engine, spam) == "ready"


def test_the_command_says_so_for_an_unknown_tenant(
    owner_engine: Engine,
    store: ObjectStore,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    import scripts.respam as tool

    monkeypatch.setattr(tool, "open_store", lambda: store)
    assert tool.main(["--tenant", "No Such Tenant Zz"]) == 1
    assert "No such tenant" in capsys.readouterr().err
