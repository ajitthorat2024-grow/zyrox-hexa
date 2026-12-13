"""SYN1d: label source, the loader's shape, the trainer filter and the per-source eval report.

No database. A fake session answers the eval's queries (the pattern of test_fast_retrain_eval_nodb).
Invented data only; the report holds counts and topic names.
"""

import json
import os
import re
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest

from zyrox.classify import evaluation
from zyrox.classify.evaluation import Report, evaluate, format_report
from zyrox.llm import FakeBackend, LlmClient, get_client

ROOT = Path(__file__).resolve().parents[2]
TENANT = uuid4()
TOPICS = ["Delivery", "Billing", "Refunds"]
ANSWER = json.dumps(
    {
        "action_level": "info_only",
        "topic": "Delivery",
        "intent": "DELIVERY_ISSUE",
        "order_id": None,
        "reason": "Invented reason",
    }
)


def run_script(*args: str, environment: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "LLM_MODE": "fake", "ENVIRONMENT": environment}
    return subprocess.run(  # noqa: S603
        [sys.executable, "-m", "scripts.seed_synthetic", *args],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


# ------------------------------------------------------------- migration 0019 (static)


def migration_text() -> str:
    files = sorted((ROOT / "migrations" / "versions").glob("0019*.py"))
    assert len(files) == 1, "migration 0019 is missing"
    return files[0].read_text(encoding="utf-8")


def test_migration_0019_follows_0018_and_adds_the_source_column() -> None:
    source = migration_text()
    assert re.search(r"down_revision[^=]*=\s*[\"']0018[\"']", source)
    lowered = source.lower()
    assert "add column source" in lowered
    for value in ("human", "synthetic", "synthetic_eval"):
        assert f"'{value}'" in lowered
    assert "default 'human'" in lowered


def test_migration_0019_lets_only_non_human_rows_skip_the_user() -> None:
    lowered = migration_text().lower()
    assert "user_id drop not null" in lowered
    assert "source <> 'human' or user_id is not null" in lowered


def test_migration_0019_downgrade_removes_synthetic_rows_before_restoring_not_null() -> None:
    lowered = migration_text().lower()
    down = lowered[lowered.index("def downgrade") :]
    assert "delete from corrections where source <> 'human'" in down
    assert down.index("delete from corrections") < down.index("set not null")
    assert "drop column" in down and "source" in down


def test_migration_0019_leaves_row_level_security_alone() -> None:
    lowered = migration_text().lower()
    for word in ("disable row level security", "drop policy", "create policy", "grant "):
        assert word not in lowered


# ------------------------------------------------------------- loader and subcommand


def test_the_loader_module_exposes_load_labels_and_never_uses_an_owner_connection() -> None:
    from zyrox.synthetic import load

    assert callable(load.load_labels)
    source = (ROOT / "src" / "zyrox" / "synthetic" / "load.py").read_text(encoding="utf-8")
    assert "migration_database_url" not in source
    assert "superuser" not in source.lower()
    assert "create_engine(" not in source  # the caller hands it a tenant session


def test_the_loader_source_never_touches_classifications_with_a_write() -> None:
    source = (ROOT / "src" / "zyrox" / "synthetic" / "load.py").read_text(encoding="utf-8").lower()
    assert not re.search(r"(update|insert\s+into|delete\s+from)\s+classifications", source)


def test_load_labels_is_a_subcommand_with_tenant_and_labels_options() -> None:
    result = run_script("load-labels", "--help", environment="local")
    assert result.returncode == 0
    for option in ("--tenant", "--labels"):
        assert option in result.stdout
    assert "load-labels" in run_script("--help", environment="local").stdout


@pytest.mark.parametrize("environment", ["production", "staging", "prod"])
def test_load_labels_refuses_outside_local(environment: str) -> None:
    result = run_script("load-labels", environment=environment)
    assert result.returncode != 0
    assert "local" in (result.stdout + result.stderr).lower()


def test_the_local_guard_runs_before_the_labels_file_is_read(tmp_path: Path) -> None:
    missing = tmp_path / "nothing.jsonl"
    result = run_script("load-labels", "--labels", str(missing), environment="production")
    assert result.returncode == 1
    assert "local" in result.stderr.lower()


# ------------------------------------------------------------- the trainer filter (static)


def test_the_fast_tier_training_query_leaves_out_the_held_out_split() -> None:
    from zyrox.classify import fast

    query = " ".join(str(fast._LABELS).lower().split())
    assert "k.source <> 'synthetic_eval'" in query
    assert "k.field = 'topic'" in query  # the old filter stays


# ------------------------------------------------------------- eval report, fake session


class Result:
    def __init__(self, value: Any) -> None:
        self.value = value

    def all(self) -> Any:
        return self.value

    def one_or_none(self) -> Any:
        return self.value

    def scalar_one(self) -> Any:
        return self.value

    def scalar(self) -> Any:
        return self.value

    def scalar_one_or_none(self) -> Any:
        return self.value


class Session:
    def __init__(self, rows: list[Any]) -> None:
        self.rows = rows
        self.statements: list[str] = []

    def execute(self, statement: Any, params: dict[str, Any] | None = None) -> Result:
        sql = str(statement)
        self.statements.append(sql)
        if "from corrections" in sql:
            return Result(self.rows)
        if "from fast_models" in sql:
            return Result(None)
        if "select name from tenants" in sql:
            return Result("Acme Shop")
        raise AssertionError(f"unexpected statement: {sql[:60]}")


class Llm:
    def __init__(self) -> None:
        self.asked = 0

    def client(self) -> LlmClient:
        def reply(*_: object) -> str:
            self.asked += 1
            return ANSWER

        return get_client(fake=FakeBackend(reply))


class Store:
    def get(self, _ref: str) -> bytes:
        raise AssertionError("these messages have no stored body")


def row(source: str, *, truth: str = "Delivery", first_ai: str = "Delivery") -> Any:
    return SimpleNamespace(
        id=uuid4(),
        truth=truth,
        first_ai=first_ai,
        subject="Invented subject",
        from_name=None,
        text_ref=None,
        mailbox_type="company",
        method="llm",
        embedding_model=None,
        model=None,
        source=source,
    )


def evaluate_rows(
    monkeypatch: pytest.MonkeyPatch, rows: list[Any], *, stored: bool
) -> tuple[Report, Llm]:
    session = Session(rows)

    @contextmanager
    def tenant_session(_engine: object, _tenant: object) -> Any:
        yield session

    monkeypatch.setattr(evaluation, "tenant_session", tenant_session)
    monkeypatch.setattr(evaluation, "ensure_topics", lambda *_a, **_k: list(TOPICS))
    monkeypatch.setattr(evaluation, "descriptions", lambda *_a, **_k: {})
    llm = Llm()
    report = evaluate(
        object(),  # type: ignore[arg-type]  # fake engine
        Store(),  # type: ignore[arg-type]  # fake store
        llm.client(),
        TENANT,
        stored=stored,
    )
    return report, llm


MIXED = [
    ("human", "Delivery", "Delivery"),
    ("human", "Billing", "Delivery"),
    ("synthetic", "Delivery", "Delivery"),
    ("synthetic", "Delivery", "Delivery"),
    ("synthetic_eval", "Delivery", "Billing"),
]


def mixed_rows() -> list[Any]:
    return [row(source, truth=truth, first_ai=first) for source, truth, first in MIXED]


def per_source(report: Report, name: str) -> list[int]:
    return list(report.by_source.get(name, [0, 0]))


def test_the_label_query_returns_the_source_of_the_newest_topic_label(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = Session([])

    @contextmanager
    def tenant_session(_engine: object, _tenant: object) -> Any:
        yield session

    monkeypatch.setattr(evaluation, "tenant_session", tenant_session)
    monkeypatch.setattr(evaluation, "ensure_topics", lambda *_a, **_k: list(TOPICS))
    monkeypatch.setattr(evaluation, "descriptions", lambda *_a, **_k: {})
    evaluate(object(), Store(), Llm().client(), TENANT, stored=True)  # type: ignore[arg-type]
    corrections_query = next(s for s in session.statements if "from corrections" in s)
    assert "source" in corrections_query


def test_stored_mode_counts_each_source_on_its_own(monkeypatch: pytest.MonkeyPatch) -> None:
    report, llm = evaluate_rows(monkeypatch, mixed_rows(), stored=True)
    assert per_source(report, "human") == [2, 1]
    assert per_source(report, "synthetic") == [2, 2]
    assert per_source(report, "synthetic_eval") == [1, 0]
    assert (report.labelled, report.correct) == (5, 3)  # the headline still adds up
    assert llm.asked == 0


def test_live_mode_counts_each_source_on_its_own(monkeypatch: pytest.MonkeyPatch) -> None:
    # The fake LLM always says Delivery.
    report, llm = evaluate_rows(monkeypatch, mixed_rows(), stored=False)
    assert per_source(report, "human") == [2, 1]
    assert per_source(report, "synthetic") == [2, 2]
    assert per_source(report, "synthetic_eval") == [1, 1]
    assert llm.asked == 5


def test_the_report_prints_separate_lines_for_human_synthetic_and_held_out(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    report, _ = evaluate_rows(monkeypatch, mixed_rows(), stored=True)
    lines = format_report(report).splitlines()
    human = [ln for ln in lines if ln.startswith("human labels")]
    train = [ln for ln in lines if ln.startswith("synthetic") and "train" in ln]
    held = [ln for ln in lines if ln.startswith("synthetic") and "held out" in ln]
    assert len(human) == len(train) == len(held) == 1
    assert re.search(r"\b2, 1 correct \(50%\)", human[0])
    assert re.search(r"\b2, 2 correct \(100%\)", train[0])
    assert re.search(r"\b1, 0 correct \(0%\)", held[0])


def test_with_only_synthetic_labels_the_eval_still_runs_and_shows_no_human_accuracy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rows = [row("synthetic"), row("synthetic_eval", first_ai="Billing")]
    report, _ = evaluate_rows(monkeypatch, rows, stored=True)
    assert report.labelled == 2
    text = format_report(report)
    assert "synthetic" in text
    assert not re.search(r"^human labels: [1-9]", text, re.M)


def test_with_no_labels_the_report_is_empty_and_the_script_says_so() -> None:
    assert Report().labelled == 0
    source = (ROOT / "scripts" / "classify_eval.py").read_text(encoding="utf-8")
    assert "No labelled messages" in source  # the existing message is kept


def test_the_report_text_holds_counts_and_names_only(monkeypatch: pytest.MonkeyPatch) -> None:
    rows = mixed_rows()
    for item in rows:
        item.subject = "Words from an invented subject"
    report, _ = evaluate_rows(monkeypatch, rows, stored=True)
    text = format_report(report)
    assert "invented subject" not in text
    assert "@" not in text
    assert "synthetic.example" not in text


def test_the_optimism_note_for_trained_labels_is_kept() -> None:
    report = Report(labelled=1, correct=1, by_method={"ml": [1, 1]})
    assert "ml accuracy is optimistic" in format_report(report)
