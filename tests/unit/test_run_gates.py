"""scripts/run_gates.py picks the right gates and never treats a missing tool as a pass."""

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


def test_a_missing_tool_is_reported_as_missing_not_passed() -> None:
    result = run_gate(Gate("imaginary", [["zyrox-no-such-tool-xyz", "--version"]]))
    assert result.status == "MISSING"


@pytest.mark.parametrize(
    "command_line",
    [
        r"C:\Users\x\zyrox-platform\.venv\Scripts\python.exe -m apps.worker",
        r'"C:\Program Files\Python312\python.exe" -m apps.worker',
        "python3.12 -m apps.worker",
        "/repo/.venv/bin/python -m apps.worker --once",
    ],
)
def test_real_worker_process_is_detected(command_line: str) -> None:
    assert run_gates.is_worker_command(command_line)


@pytest.mark.parametrize(
    "command_line",
    [
        'bash.exe -c "source snap.sh && .venv/Scripts/python -m apps.worker"',
        "nohup.exe .venv/Scripts/python -m apps.worker",
        "powershell -Command \"Get-CimInstance | Where { $_.CommandLine -like '*apps.worker*' }\"",
        "python -m apps.worker_tools",
        "python -m pytest tests/unit/test_apps.worker.py",
        "",
    ],
)
def test_wrapper_text_is_not_the_worker(command_line: str) -> None:
    assert not run_gates.is_worker_command(command_line)
