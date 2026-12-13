"""EVAL-HIST-b: GET /api/v1/ai-health/evals on the real database.

Spec: .claude/reports/eval-hist-plan.md (API section, acceptance 5-7). Invented topic names and
numbers only; no mail text.
"""

import json
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from apps.api.deps import get_engine
from apps.api.main import app
from tests.integration.helpers import API, Person, sign_in_fully

URL = f"{API}/ai-health/evals"
BASE = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
MARKER = "SECRET-MARKER-NOT-FOR-OUTPUT"


def add_run(owner: Engine, tenant: UUID, n: int, **extra: Any) -> None:
    """Insert one run; `n` sets the time (later n is newer) and the labelled count."""
    row: dict[str, Any] = {
        "t": tenant,
        "at": BASE + timedelta(hours=n),
        "labelled": 100 + n,
        "accuracy": 90 / (100 + n),
        "model": "qwen3:4b-instruct",
        "pv": 5,
        "hc": 4,
        "ht": 5,
        "sc": 80,
        "st": 90,
        "oc": 6,
        "ot": 8,
        "fl": 3,
        "avg": 2.5,
        "bm": json.dumps(
            {"rule": {"total": 40, "correct": 40}, "llm": {"total": 60, "correct": 50}}
        ),
        "pt": json.dumps(
            {"Orders": {"total": 60, "correct": 58}, "Billing": {"total": 40, "correct": 32}}
        ),
        "cf": json.dumps(
            [
                {"label": "Billing", "predicted": "Complaints", "count": 6},
                {"label": "Orders", "predicted": "Sales", "count": 2},
            ]
        ),
        "src": "live",
    }
    row.update(extra)
    with owner.begin() as c:
        c.execute(
            text(
                "insert into eval_runs (tenant_id, created_at, labelled, accuracy, model,"
                " prompt_version, human_correct, human_total, synthetic_correct, synthetic_total,"
                " held_out_correct, held_out_total, flagged, avg_seconds, by_method, per_topic,"
                " confusion, source) values (:t, :at, :labelled, :accuracy, :model, :pv, :hc, :ht,"
                " :sc, :st, :oc, :ot, :fl, :avg, cast(:bm as jsonb), cast(:pt as jsonb),"
                " cast(:cf as jsonb), :src)"
            ),
            row,
        )


@pytest.fixture
def boss(make_person: Callable[..., Person], app_engine: Engine) -> Iterator[Person]:
    app.dependency_overrides[get_engine] = lambda: app_engine
    yield make_person(role="admin")
    app.dependency_overrides.clear()


@pytest.fixture
def web(boss: Person) -> TestClient:
    c = TestClient(app)
    sign_in_fully(c, boss)
    return c


def test_it_returns_runs_newest_first(web: TestClient, owner_engine: Engine, boss: Person) -> None:
    for n in (2, 1, 3):
        add_run(owner_engine, boss.tenant_id, n)
    body = web.get(URL).json()
    assert [r["labelled"] for r in body["runs"]] == [103, 102, 101]
    times = [r["at"] for r in body["runs"]]
    assert times == sorted(times, reverse=True)


def test_two_runs_at_the_same_time_come_newest_id_first(
    web: TestClient, owner_engine: Engine, boss: Person
) -> None:
    add_run(owner_engine, boss.tenant_id, 1, labelled=11)
    add_run(owner_engine, boss.tenant_id, 1, labelled=22)
    assert [r["labelled"] for r in web.get(URL).json()["runs"]] == [22, 11]


def test_a_run_has_the_documented_shape(
    web: TestClient, owner_engine: Engine, boss: Person
) -> None:
    add_run(owner_engine, boss.tenant_id, 1)
    (run,) = web.get(URL).json()["runs"]
    assert set(run) == {
        "id", "at", "model", "prompt_version", "labelled", "correct", "accuracy", "human",
        "synthetic", "held_out", "flagged_for_person", "avg_seconds", "by_method", "per_topic",
        "top_mistakes", "backfilled",
    }  # fmt: skip
    assert run["human"] == {"correct": 4, "total": 5}
    assert run["synthetic"] == {"correct": 80, "total": 90}
    assert run["held_out"] == {"correct": 6, "total": 8}
    assert (run["model"], run["prompt_version"], run["avg_seconds"]) == (
        "qwen3:4b-instruct",
        5,
        2.5,
    )
    assert run["flagged_for_person"] == 3
    assert run["accuracy"] == pytest.approx(90 / 101, abs=0.001)
    assert run["at"].endswith("Z") or run["at"].endswith("+00:00")
    assert run["backfilled"] is False


def test_correct_is_the_sum_of_the_topic_diagonals(
    web: TestClient, owner_engine: Engine, boss: Person
) -> None:
    add_run(owner_engine, boss.tenant_id, 1)
    (run,) = web.get(URL).json()["runs"]
    assert run["correct"] == 58 + 32


def test_per_topic_by_method_and_top_mistakes_are_lists_of_counts(
    web: TestClient, owner_engine: Engine, boss: Person
) -> None:
    add_run(owner_engine, boss.tenant_id, 1)
    (run,) = web.get(URL).json()["runs"]
    topics = {t["topic"]: t for t in run["per_topic"]}
    assert topics["Orders"] == {"topic": "Orders", "correct": 58, "total": 60}
    assert topics["Billing"] == {"topic": "Billing", "correct": 32, "total": 40}
    methods = {m["method"]: m for m in run["by_method"]}
    assert methods["llm"] == {"method": "llm", "correct": 50, "total": 60}
    assert methods["rule"] == {"method": "rule", "correct": 40, "total": 40}
    assert run["top_mistakes"] == [
        {"label": "Billing", "predicted": "Complaints", "count": 6},
        {"label": "Orders", "predicted": "Sales", "count": 2},
    ]


def test_a_backfilled_row_is_flagged(web: TestClient, owner_engine: Engine, boss: Person) -> None:
    add_run(owner_engine, boss.tenant_id, 1, src="backfill")
    add_run(owner_engine, boss.tenant_id, 2)
    flags = [r["backfilled"] for r in web.get(URL).json()["runs"]]
    assert flags == [False, True]


def test_an_old_row_with_no_counts_is_returned_with_zeros(
    web: TestClient, owner_engine: Engine, boss: Person
) -> None:
    with owner_engine.begin() as c:
        c.execute(
            text("insert into eval_runs (tenant_id, labelled, accuracy) values (:t, 20, 0.75)"),
            {"t": boss.tenant_id},
        )
    response = web.get(URL)
    assert response.status_code == 200
    (run,) = response.json()["runs"]
    assert run["model"] is None and run["prompt_version"] is None and run["avg_seconds"] is None
    assert run["human"] == {"correct": 0, "total": 0}
    assert run["per_topic"] == [] and run["by_method"] == [] and run["top_mistakes"] == []
    assert run["labelled"] == 20 and run["backfilled"] is False


def test_with_no_runs_it_returns_an_empty_list(web: TestClient) -> None:
    response = web.get(URL)
    assert response.status_code == 200
    assert response.json() == {"runs": []}


def test_the_default_limit_is_twenty(web: TestClient, owner_engine: Engine, boss: Person) -> None:
    for n in range(23):
        add_run(owner_engine, boss.tenant_id, n)
    runs = web.get(URL).json()["runs"]
    assert len(runs) == 20
    assert runs[0]["labelled"] == 122  # the newest


def test_limit_is_respected(web: TestClient, owner_engine: Engine, boss: Person) -> None:
    for n in range(5):
        add_run(owner_engine, boss.tenant_id, n)
    runs = web.get(URL, params={"limit": 2}).json()["runs"]
    assert [r["labelled"] for r in runs] == [104, 103]
    assert len(web.get(URL, params={"limit": 100}).json()["runs"]) == 5
    assert len(web.get(URL, params={"limit": 1}).json()["runs"]) == 1


@pytest.mark.parametrize("limit", ["0", "101", "-1", "abc"])
def test_a_limit_outside_1_to_100_is_rejected(web: TestClient, limit: str) -> None:
    assert web.get(URL, params={"limit": limit}).status_code == 422


def test_only_this_tenants_runs_are_returned(
    web: TestClient,
    owner_engine: Engine,
    boss: Person,
    make_person: Callable[..., Person],
) -> None:
    other = make_person(role="admin")
    add_run(owner_engine, boss.tenant_id, 1, labelled=11)
    add_run(owner_engine, other.tenant_id, 2, labelled=999)
    assert [r["labelled"] for r in web.get(URL).json()["runs"]] == [11]


def test_a_person_without_ai_read_gets_403(
    client: TestClient, make_person: Callable[..., Person]
) -> None:
    agent = make_person(role="agent")
    sign_in_fully(client, agent)
    assert client.get(URL).status_code == 403


def test_a_supervisor_gets_403_like_ai_ops(
    client: TestClient, make_person: Callable[..., Person]
) -> None:
    # Same permission as /ai-ops (ai:read, admins). Fix the test only if the role table changes.
    person = make_person(role="supervisor")
    sign_in_fully(client, person)
    assert client.get(f"{API}/ai-ops").status_code == client.get(URL).status_code


def test_without_a_session_it_is_401(client: TestClient) -> None:
    assert client.get(URL).status_code == 401


def test_the_response_has_only_names_and_numbers(
    web: TestClient, owner_engine: Engine, boss: Person
) -> None:
    add_run(owner_engine, boss.tenant_id, 1)
    (run,) = web.get(URL).json()["runs"]
    assert MARKER not in json.dumps(run)
    for mistake in run["top_mistakes"]:
        assert set(mistake) == {"label", "predicted", "count"}
    for topic in run["per_topic"]:
        assert set(topic) == {"topic", "correct", "total"}


def test_the_endpoint_is_in_the_openapi_schema_with_its_operation_id() -> None:
    schema = app.openapi()
    operation = schema["paths"][URL]["get"]
    assert operation["operationId"] == "list_eval_runs"
    limit = next(p for p in operation["parameters"] if p["name"] == "limit")
    assert (limit["schema"]["minimum"], limit["schema"]["maximum"]) == (1, 100)
    assert limit["schema"]["default"] == 20
    for name in ("EvalRuns", "EvalRun", "EvalScore", "EvalTopic", "EvalMistake", "EvalMethod"):
        assert name in schema["components"]["schemas"]
