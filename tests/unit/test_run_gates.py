"""scripts/run_gates.py picks the right gates and never treats a missing tool as a pass."""

import re
import subprocess
from pathlib import Path
from typing import Any

import pytest

from scripts import run_gates
from scripts.run_gates import Gate, plan_gates, run_gate


def names(full: bool, files: list[str] | None) -> list[str]:
    gates, skipped = plan_gates(full, files)
    return [g.name for g in gates] + [f"skip: {s.name}" for s in skipped]


def test_quick_mode_runs_the_core_gates_and_unit_tests() -> None:
    picked = names(False, ["src/zyrox/classify/rules.py"])
    for gate in ("ruff format", "ruff lint", "mypy --strict", "semgrep", "pytest (unit)"):
        assert gate in picked
    assert "skip: dashboard checks" in picked
    assert not any("real database" in name for name in picked)


def test_full_mode_runs_database_tests_and_the_roundtrip_only_for_migrations() -> None:
    without = names(True, ["src/zyrox/classify/rules.py"])
    assert "pytest (all, real database, coverage 90)" in without
    assert "skip: migrations apply, undo, apply" in without
    assert "API client matches the API" in without

    with_migration = names(True, ["migrations/versions/0018_customer_sources.py"])
    assert "migrations apply, undo, apply" in with_migration


def test_dashboard_change_adds_dashboard_gates_and_screen_tests() -> None:
    picked = names(True, ["apps/dashboard/src/app/knowledge/page.tsx"])
    assert "dashboard typecheck" in picked
    assert "dashboard screen tests (Playwright, mock data)" in picked


def test_unknown_changes_run_everything() -> None:
    picked = names(True, None)
    assert "migrations apply, undo, apply" in picked
    assert "dashboard screen tests (Playwright, mock data)" in picked


def test_database_gate_requires_the_database() -> None:
    gates, _ = plan_gates(True, [])
    (db,) = [g for g in gates if "real database" in g.name]
    assert db.env == {"REQUIRE_DB": "1"}


def test_full_mode_has_the_no_database_ci_gate_before_the_database_gate() -> None:
    gates, _ = plan_gates(True, [])
    order = [g.name for g in gates]
    (gate,) = [g for g in gates if g.name == run_gates.NO_DB_GATE_NAME]
    assert gate.name == "pytest (no database, as CI python job, coverage 65)"
    assert gate.commands == [["uv", "run", "pytest", "-q", "--cov", "--cov-fail-under=65"]]
    assert gate.env == {
        "DATABASE_URL": "postgresql+psycopg://app:x@127.0.0.1:1/platform",
        "MIGRATION_DATABASE_URL": "postgresql+psycopg://owner:x@127.0.0.1:1/platform",
        "REQUIRE_DB": "",
    }
    assert order.index(gate.name) < order.index("pytest (all, real database, coverage 90)")


def test_quick_mode_has_no_no_database_gate() -> None:
    assert not any("no database" in name for name in names(False, []))


def test_empty_require_db_overrides_an_inherited_value(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REQUIRE_DB", "1")
    seen: dict[str, str] = {}

    def fake_run(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        seen.update(kwargs["env"])
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setattr(run_gates, "resolve", lambda command: list(command))
    gates, _ = plan_gates(True, [])
    (gate,) = [g for g in gates if g.name == run_gates.NO_DB_GATE_NAME]
    assert run_gate(gate).status == "PASS"
    assert seen["REQUIRE_DB"] == ""


def test_coverage_floor_matches_ci_yml() -> None:
    text = (run_gates.ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    step = re.search(
        r"name: Tests, and a coverage floor.*?run: .*?--cov-fail-under=(\d+)", text, re.DOTALL
    )
    assert step is not None
    assert int(step.group(1)) == run_gates.CI_COVERAGE_FLOOR


def test_a_missing_tool_is_reported_as_missing_not_passed() -> None:
    result = run_gate(Gate("imaginary", [["zyrox-no-such-tool-xyz", "--version"]]))
    assert result.status == "MISSING"


def test_the_worker_process_scan_is_gone() -> None:
    # Tests now use their own database, bucket and Valkey index (iso-plan), so a running
    # dev worker is harmless and the gate no longer looks for it.
    for name in ("worker_is_running", "is_worker_command", "WORKER_ARGS", "PYTHON_PROGRAM"):
        assert not hasattr(run_gates, name)


def test_full_mode_does_not_fail_or_skip_gates_when_a_worker_is_running(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    ran: list[str] = []

    def fake_run_gate(gate: Gate) -> run_gates.Result:
        ran.append(gate.name)
        return run_gates.Result(gate.name, "PASS", 0, 0)

    monkeypatch.setattr(run_gates, "run_gate", fake_run_gate)
    monkeypatch.setattr(run_gates, "changed_files", lambda base: [])
    monkeypatch.setattr(run_gates, "real_mail_warnings", lambda base: [])
    monkeypatch.setattr(run_gates, "ROOT", tmp_path)
    monkeypatch.setattr(run_gates, "REPORT", tmp_path / "gates-latest.md")
    # Even if some old code looked for a worker process, it must not matter.
    monkeypatch.setattr(
        subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, "", "")
    )

    assert run_gates.main(["--full"]) == 0
    assert "pytest (all, real database, coverage 90)" in ran
    report = (tmp_path / "gates-latest.md").read_text(encoding="utf-8")
    assert "worker stopped during database tests" not in report


def test_the_report_says_which_database_and_bucket_the_tests_use(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(
        run_gates, "run_gate", lambda gate: run_gates.Result(gate.name, "PASS", 0, 0)
    )
    monkeypatch.setattr(run_gates, "changed_files", lambda base: [])
    monkeypatch.setattr(run_gates, "real_mail_warnings", lambda base: [])
    monkeypatch.setattr(run_gates, "ROOT", tmp_path)
    monkeypatch.setattr(run_gates, "REPORT", tmp_path / "gates-latest.md")
    run_gates.main(["--full"])
    report = (tmp_path / "gates-latest.md").read_text(encoding="utf-8")
    assert "platform_test" in report
    assert "zyrox-test" in report


# ---------- the address check ----------


@pytest.mark.parametrize(
    "line",
    [
        "@pytest.mark.slow",
        '    @app.get("/x")',
        ")@foo.bar",
        "result = weights@np.array(v)",
        "y = a@b.attr.more",
        '@router.post("/a")',
    ],
)
def test_code_that_looks_like_an_address_is_not_flagged(line: str) -> None:
    assert run_gates.unsafe_domains(line) == []


@pytest.mark.parametrize(
    "line",
    [
        "jane.doe@acme-corp.com",
        "Contact bob@corp.co.in.",
        "a@b.com, c@d.test",
        "x@mail.example.org.evil.com",
    ],
)
def test_an_address_at_a_real_looking_domain_is_flagged(line: str) -> None:
    assert run_gates.unsafe_domains(line) != []


@pytest.mark.parametrize(
    "line",
    ["a@b.test", "a@b.example", "a@example.com", "a@x.invalid", "a@host.localhost"],
)
def test_reserved_domains_are_never_flagged(line: str) -> None:
    assert run_gates.unsafe_domains(line) == []


def test_real_mail_warnings_name_the_file_and_line_but_never_the_address(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    diff = (
        "+++ b/docs/notes.md\n"
        "@@ -0,0 +4,2 @@\n"
        "+nothing here\n"
        "+write to jane.doe@acme-corp.com today\n"
    )

    def fake_run(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(argv, 0, diff, "")

    monkeypatch.setattr(subprocess, "run", fake_run)
    warnings = run_gates.real_mail_warnings("main")
    assert warnings == ["docs/notes.md:5"]
    assert not any("@" in w or "acme" in w for w in warnings)
