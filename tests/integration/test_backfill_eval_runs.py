"""EVAL-HIST-a: `scripts/backfill_eval_runs.py` adds the two earlier eval runs, once.

Spec: .claude/reports/eval-hist-plan.md (Backfill and acceptance 9 and 10). Counts only.
"""

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import Engine, text

from scripts.backfill_eval_runs import main
from tests.integration.helpers import Person
from tests.integration.reclassify_helpers import rename_tenant

RUN_1 = datetime(2026, 12, 13, 11, 57, tzinfo=UTC)
RUN_2 = datetime(2026, 12, 13, 15, 45, tzinfo=UTC)


def runs(owner: Engine, tenant: UUID) -> list[Any]:
    with owner.connect() as c:
        return list(
            c.execute(
                text("select * from eval_runs where tenant_id = :t order by created_at"),
                {"t": tenant},
            ).mappings()
        )


@pytest.fixture
def named(make_person: Callable[..., Person], owner_engine: Engine) -> tuple[Person, str]:
    person = make_person(role="admin")
    return person, rename_tenant(owner_engine, person.tenant_id)


def test_the_backfill_adds_two_rows_marked_backfill(
    owner_engine: Engine, named: tuple[Person, str], capsys: pytest.CaptureFixture[str]
) -> None:
    person, name = named
    assert main(["--tenant", name]) == 0
    assert "inserted 2, skipped 0" in capsys.readouterr().out
    first, second = runs(owner_engine, person.tenant_id)
    assert first["source"] == second["source"] == "backfill"
    assert first["created_at"] == RUN_1 and second["created_at"] == RUN_2


def test_the_two_runs_hold_the_known_totals(
    owner_engine: Engine, named: tuple[Person, str]
) -> None:
    person, name = named
    main(["--tenant", name])
    first, second = runs(owner_engine, person.tenant_id)
    assert (first["labelled"], second["labelled"]) == (720, 720)
    assert round(first["accuracy"] * 720) == 668
    assert round(second["accuracy"] * 720) == 664
    assert (first["prompt_version"], second["prompt_version"]) == (4, 5)
    assert first["model"] == second["model"] == "qwen3:4b-instruct"
    assert (first["flagged"], second["flagged"]) == (31, 10)
    assert (first["held_out_correct"], first["held_out_total"]) == (135, 143)
    assert (second["held_out_correct"], second["held_out_total"]) == (131, 143)
    for row in (first, second):
        assert (row["human_correct"], row["human_total"]) == (4, 5)
        assert (row["synthetic_correct"], row["synthetic_total"]) == (529, 572)


def test_the_stored_per_topic_totals_add_up_to_720(
    owner_engine: Engine, named: tuple[Person, str]
) -> None:
    person, name = named
    main(["--tenant", name])
    first, second = runs(owner_engine, person.tenant_id)
    for row, correct in ((first, 668), (second, 664)):
        assert sum(t["total"] for t in row["per_topic"].values()) == 720
        assert sum(t["correct"] for t in row["per_topic"].values()) == correct
    assert first["per_topic"]["Orders"] == {"total": 155, "correct": 154}


def test_the_stored_methods_and_mistakes_match_the_earlier_runs(
    owner_engine: Engine, named: tuple[Person, str]
) -> None:
    person, name = named
    main(["--tenant", name])
    first, second = runs(owner_engine, person.tenant_id)
    assert first["by_method"] == {
        "rule": {"total": 208, "correct": 208},
        "llm": {"total": 512, "correct": 460},
    }
    assert second["by_method"]["llm"] == {"total": 512, "correct": 456}
    assert first["confusion"][0] == {"label": "Delivery", "predicted": "Complaints", "count": 25}
    assert second["confusion"][0] == {"label": "Delivery", "predicted": "Complaints", "count": 31}
    assert all(p["label"] != p["predicted"] for p in first["confusion"] + second["confusion"])


def test_running_it_twice_still_leaves_two_rows(
    owner_engine: Engine, named: tuple[Person, str], capsys: pytest.CaptureFixture[str]
) -> None:
    person, name = named
    assert main(["--tenant", name]) == 0
    capsys.readouterr()
    assert main(["--tenant", name]) == 0
    assert "inserted 0, skipped 2" in capsys.readouterr().out
    assert len(runs(owner_engine, person.tenant_id)) == 2


def test_a_live_run_is_kept_next_to_the_backfill(
    owner_engine: Engine, named: tuple[Person, str]
) -> None:
    person, name = named
    with owner_engine.begin() as c:
        c.execute(
            text("insert into eval_runs (tenant_id, labelled, accuracy) values (:t, 20, 0.5)"),
            {"t": person.tenant_id},
        )
    main(["--tenant", name])
    main(["--tenant", name])
    assert sorted(r["source"] for r in runs(owner_engine, person.tenant_id)) == [
        "backfill",
        "backfill",
        "live",
    ]


def test_an_unknown_tenant_exits_1_and_writes_nothing(
    owner_engine: Engine, named: tuple[Person, str]
) -> None:
    person, _ = named
    assert main(["--tenant", "No Such Tenant Anywhere"]) == 1
    assert runs(owner_engine, person.tenant_id) == []


def test_it_writes_only_under_the_named_tenant(
    owner_engine: Engine, named: tuple[Person, str], make_person: Callable[..., Person]
) -> None:
    person, name = named
    other = make_person(role="admin")
    main(["--tenant", name])
    assert len(runs(owner_engine, person.tenant_id)) == 2
    assert runs(owner_engine, other.tenant_id) == []
