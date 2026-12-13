"""EVAL-HIST-a: `save_run`, the classify_eval command and old reads, on the real database.

Spec: .claude/reports/eval-hist-plan.md. Invented topic names and numbers only.
"""

import json
from collections import Counter
from collections.abc import Callable
from typing import Any
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.exc import IntegrityError

from apps.api.main import app
from tests.integration.helpers import API, Person, sign_in_fully
from tests.integration.reclassify_helpers import rename_tenant
from zyrox.classify.evaluation import Report, save_run
from zyrox.common.db import tenant_session


def full_report() -> Report:
    return Report(
        labelled=20,
        correct=15,
        needs_person=3,
        seconds=20.0,
        calls=10,
        confusion=Counter(
            {
                ("Orders", "Orders"): 9,
                ("Orders", "Sales"): 1,
                ("Billing", "Billing"): 6,
                ("Billing", "Complaints"): 4,
            }
        ),
        by_source={"human": [4, 3], "synthetic": [10, 8], "synthetic_eval": [6, 4]},
        by_method={"rule": [8, 8], "llm": [12, 7]},
        model="qwen3:4b-instruct",
        prompt_version=5,
    )


def rows(owner: Engine, tenant: UUID) -> list[Any]:
    with owner.connect() as c:
        return list(
            c.execute(
                text("select * from eval_runs where tenant_id = :t order by id"), {"t": tenant}
            ).mappings()
        )


@pytest.fixture
def boss(make_person: Callable[..., Person]) -> Person:
    return make_person(role="admin")


def test_save_run_writes_exactly_one_row_with_all_the_counts(
    app_engine: Engine, owner_engine: Engine, boss: Person
) -> None:
    with tenant_session(app_engine, boss.tenant_id) as session:
        new_id = save_run(session, full_report(), boss.tenant_id)
    (row,) = rows(owner_engine, boss.tenant_id)
    assert row["id"] == new_id
    assert (row["labelled"], row["accuracy"]) == (20, 0.75)
    assert (row["model"], row["prompt_version"]) == ("qwen3:4b-instruct", 5)
    assert (row["human_correct"], row["human_total"]) == (3, 4)
    assert (row["synthetic_correct"], row["synthetic_total"]) == (8, 10)
    assert (row["held_out_correct"], row["held_out_total"]) == (4, 6)
    assert row["flagged"] == 3
    assert row["avg_seconds"] == 2.0
    assert row["source"] == "live"
    assert row["by_method"]["llm"] == {"total": 12, "correct": 7}
    assert row["per_topic"]["Orders"] == {"total": 10, "correct": 9}
    assert row["confusion"][0] == {"label": "Billing", "predicted": "Complaints", "count": 4}


def test_stored_per_topic_totals_add_up_to_labelled(
    app_engine: Engine, owner_engine: Engine, boss: Person
) -> None:
    with tenant_session(app_engine, boss.tenant_id) as session:
        save_run(session, full_report(), boss.tenant_id)
    (row,) = rows(owner_engine, boss.tenant_id)
    assert sum(t["total"] for t in row["per_topic"].values()) == row["labelled"]
    assert sum(t["correct"] for t in row["per_topic"].values()) == 15


def test_the_stored_row_has_only_topic_names_methods_and_numbers(
    app_engine: Engine, owner_engine: Engine, boss: Person
) -> None:
    with tenant_session(app_engine, boss.tenant_id) as session:
        save_run(session, full_report(), boss.tenant_id)
    (row,) = rows(owner_engine, boss.tenant_id)
    content = json.dumps([row["by_method"], row["per_topic"], row["confusion"]])
    allowed = {"Orders", "Sales", "Billing", "Complaints", "rule", "llm"}
    allowed |= {"total", "correct", "label", "predicted", "count"}
    words = {w for w in content.replace('"', " ").replace(":", " ").split() if w.isalpha()}
    assert words <= {w.lower() for w in allowed} | allowed


def test_each_save_adds_a_new_row(app_engine: Engine, owner_engine: Engine, boss: Person) -> None:
    for _ in range(2):
        with tenant_session(app_engine, boss.tenant_id) as session:
            save_run(session, full_report(), boss.tenant_id)
    assert len(rows(owner_engine, boss.tenant_id)) == 2


def test_correct_cannot_exceed_total(owner_engine: Engine, boss: Person) -> None:
    with pytest.raises(IntegrityError), owner_engine.begin() as c:
        c.execute(
            text(
                "insert into eval_runs (tenant_id, labelled, accuracy, human_correct, human_total)"
                " values (:t, 5, 0.5, 6, 5)"
            ),
            {"t": boss.tenant_id},
        )
    assert rows(owner_engine, boss.tenant_id) == []


@pytest.mark.parametrize("kind", ["synthetic", "held_out"])
def test_the_other_sources_have_the_same_constraint(
    owner_engine: Engine, boss: Person, kind: str
) -> None:
    with pytest.raises(IntegrityError), owner_engine.begin() as c:
        c.execute(
            text(
                f"insert into eval_runs (tenant_id, labelled, accuracy, {kind}_correct,"  # noqa: S608
                f" {kind}_total) values (:t, 5, 0.5, 3, 2)"
            ),
            {"t": boss.tenant_id},
        )


def test_an_old_row_gets_defaults_and_nulls(owner_engine: Engine, boss: Person) -> None:
    with owner_engine.begin() as c:
        c.execute(
            text("insert into eval_runs (tenant_id, labelled, accuracy) values (:t, 20, 0.75)"),
            {"t": boss.tenant_id},
        )
    (row,) = rows(owner_engine, boss.tenant_id)
    assert row["model"] is None and row["prompt_version"] is None and row["avg_seconds"] is None
    assert row["human_total"] == 0 and row["flagged"] == 0
    assert row["by_method"] == {} and row["per_topic"] == {} and row["confusion"] == []
    assert row["source"] == "live"


def test_an_unknown_source_is_rejected(owner_engine: Engine, boss: Person) -> None:
    with pytest.raises(IntegrityError), owner_engine.begin() as c:
        c.execute(
            text(
                "insert into eval_runs (tenant_id, labelled, accuracy, source)"
                " values (:t, 1, 1, 'other')"
            ),
            {"t": boss.tenant_id},
        )


def test_the_ai_ops_numbers_still_read_the_latest_accuracy_and_labelled(
    app_engine: Engine, owner_engine: Engine, boss: Person
) -> None:
    with owner_engine.begin() as c:
        c.execute(
            text("insert into eval_runs (tenant_id, labelled, accuracy) values (:t, 10, 0.5)"),
            {"t": boss.tenant_id},
        )
    web = TestClient(app)
    from apps.api.deps import get_engine

    app.dependency_overrides[get_engine] = lambda: app_engine
    try:
        sign_in_fully(web, boss)
        body = web.get(f"{API}/ai-ops").json()
        assert (body["eval_accuracy"], body["eval_labelled"]) == (0.5, 10)
        with tenant_session(app_engine, boss.tenant_id) as session:
            save_run(session, full_report(), boss.tenant_id)
        body = web.get(f"{API}/ai-ops").json()
        assert (body["eval_accuracy"], body["eval_labelled"]) == (0.75, 20)
    finally:
        app.dependency_overrides.clear()


# ---- the command ------------------------------------------------------------------------------


@pytest.fixture
def command(
    monkeypatch: pytest.MonkeyPatch, owner_engine: Engine, boss: Person
) -> Callable[..., int]:
    import scripts.classify_eval as module

    name = rename_tenant(owner_engine, boss.tenant_id)

    def fake_evaluate(*args: Any, **kwargs: Any) -> Report:
        report = full_report()
        report.partial = kwargs.get("only_method") is not None or kwargs.get("sample") is not None
        return report

    monkeypatch.setattr(module, "evaluate", fake_evaluate)

    def run(*flags: str) -> int:
        return int(module.main(["--tenant", name, *flags]))

    return run


def test_a_full_command_run_saves_one_full_row(
    owner_engine: Engine, boss: Person, command: Callable[..., int]
) -> None:
    assert command() == 0
    (row,) = rows(owner_engine, boss.tenant_id)
    assert row["model"] == "qwen3:4b-instruct" and row["prompt_version"] == 5
    assert row["held_out_total"] == 6 and row["source"] == "live"


@pytest.mark.parametrize("flags", [["--only-method", "llm"], ["--sample", "5"]])
def test_a_partial_command_run_writes_no_row(
    owner_engine: Engine, boss: Person, command: Callable[..., int], flags: list[str]
) -> None:
    assert command(*flags) == 0
    assert rows(owner_engine, boss.tenant_id) == []
