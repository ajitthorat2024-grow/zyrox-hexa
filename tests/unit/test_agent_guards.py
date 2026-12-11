"""The guard hooks in .claude/hooks/ block what agents must never do, and allow the rest."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
HOOKS = ROOT / ".claude" / "hooks"


def decision(hook: str, tool_input: dict[str, str]) -> str:
    """'deny', 'ask', or 'allow' (no output: the normal permission rules decide)."""
    payload = json.dumps({"tool_input": tool_input, "cwd": str(ROOT)})
    done = subprocess.run(  # noqa: S603
        [sys.executable, str(HOOKS / hook)],
        input=payload,
        capture_output=True,
        text=True,
        cwd=ROOT,
        check=True,
    )
    if not done.stdout.strip():
        return "allow"
    return str(json.loads(done.stdout)["hookSpecificOutput"]["permissionDecision"])


@pytest.mark.parametrize(
    "command",
    [
        "git push origin main",
        "git push -u origin HEAD:main",
        "git push --force origin feat/x",
        "git push origin +feat/x",
        "git -C . push origin main",
        "git commit --no-verify -m 'x'",
        "gh pr merge 41 --squash",
        "gh api -X PUT repos/o/r/pulls/41/merge",
        "cat .env",
        "type .secrets/google.json",
        "uvx semgrep@1.187.0 scan --config p/default --error | tail -5",
        "uv run pytest tests/unit | grep failed",
        "git add -f local-mail/x.eml",
        "git add inbox.eml",
    ],
)
def test_bash_guard_blocks(command: str) -> None:
    assert decision("guard_bash.py", {"command": command}) == "deny"


@pytest.mark.parametrize(
    "command",
    [
        "git reset --hard origin/main",
        "docker compose down --volumes",
        "rm -rf apps/dashboard/.next",
    ],
)
def test_bash_guard_asks_first(command: str) -> None:
    assert decision("guard_bash.py", {"command": command}) == "ask"


@pytest.mark.parametrize(
    "command",
    [
        "git push -u origin feat/m4-5-customer-lookup",
        "git push origin feat/domain-check",
        "uv run python -m scripts.run_gates --full",
        "uv run pytest tests/unit -q",
        "cat .env.example",
        "git add tests/fixtures/emails/refund.eml src/zyrox/customer",
        "gh pr create --base main --head feat/x --title t --body-file b.md",
        "git log --oneline origin/main..HEAD | head -5",
    ],
)
def test_bash_guard_allows_normal_work(command: str) -> None:
    assert decision("guard_bash.py", {"command": command}) == "allow"


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        (".env", "deny"),
        (".env.local", "deny"),
        (".secrets/token.json", "deny"),
        ("local-mail/a.txt", "deny"),
        ("notes/inbox.eml", "deny"),
        (".claude/settings.json", "ask"),
        (".claude/hooks/guard_bash.py", "ask"),
        (".github/workflows/ci.yml", "ask"),
        (".env.example", "allow"),
        ("tests/fixtures/emails/refund.eml", "allow"),
        ("src/zyrox/customer/resolver.py", "allow"),
    ],
)
def test_file_guard(path: str, expected: str) -> None:
    assert decision("guard_files.py", {"file_path": str(ROOT / path)}) == expected


# ---- auto mode: push develop and merge develop PRs, only while `/run-task auto` runs ----------


def load_guard(monkeypatch: pytest.MonkeyPatch, lock: Path) -> object:
    """guard_bash.py imported with the auto lock pointed at `lock` (it may not exist)."""
    import importlib.util

    monkeypatch.setenv("ZYROX_AUTO_LOCK", str(lock))
    spec = importlib.util.spec_from_file_location("guard_bash_under_test", HOOKS / "guard_bash.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def run_guard(guard: object, command: str, capsys: pytest.CaptureFixture[str]) -> str:
    capsys.readouterr()
    try:
        guard.check(command)  # type: ignore[attr-defined]
    except SystemExit:
        out = capsys.readouterr().out
        return str(json.loads(out)["hookSpecificOutput"]["permissionDecision"])
    pending = guard.PENDING_ALLOW  # type: ignore[attr-defined]
    return "pending-allow" if pending else "allow"


DEVELOP_COMMANDS = [
    "git push origin develop",
    "git push -u origin develop",
    "git push origin main:develop",
    "git push origin feat/x:develop",
]


@pytest.mark.parametrize("command", [*DEVELOP_COMMANDS, "gh pr merge 41 --squash"])
def test_develop_push_and_merge_are_denied_without_auto_mode(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    command: str,
) -> None:
    guard = load_guard(monkeypatch, tmp_path / "missing.lock")
    assert run_guard(guard, command, capsys) == "deny"


@pytest.mark.parametrize("command", DEVELOP_COMMANDS)
def test_develop_push_is_allowed_in_auto_mode(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    command: str,
) -> None:
    lock = tmp_path / "auto-run.lock"
    lock.write_text("x", encoding="utf-8")
    guard = load_guard(monkeypatch, lock)
    assert run_guard(guard, command, capsys) == "pending-allow"


def test_a_stale_auto_lock_does_not_count(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lock = tmp_path / "auto-run.lock"
    lock.write_text("x", encoding="utf-8")
    old = lock.stat().st_mtime - 25 * 3600
    os.utime(lock, (old, old))
    guard = load_guard(monkeypatch, lock)
    assert run_guard(guard, "git push origin develop", capsys) == "deny"


@pytest.mark.parametrize(
    "command",
    [
        "git push origin main",
        "git push origin develop:main",
        "git push -u origin HEAD:main",
        "git push --force origin develop",
        "git push origin +develop",
        "git push origin --delete develop",
        "git commit --no-verify -m x",
        "gh api -X PUT repos/o/r/pulls/41/merge",
    ],
)
def test_main_force_and_no_verify_stay_blocked_in_auto_mode(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    command: str,
) -> None:
    lock = tmp_path / "auto-run.lock"
    lock.write_text("x", encoding="utf-8")
    guard = load_guard(monkeypatch, lock)
    assert run_guard(guard, command, capsys) == "deny"


@pytest.mark.parametrize(
    ("command", "base", "expected"),
    [
        ("gh pr merge 41 --squash", "develop", "pending-allow"),
        ("gh pr merge 41 --squash --delete-branch", "develop", "pending-allow"),
        ("gh pr merge 41 --squash", "main", "deny"),
        ("gh pr merge 41 --squash", "", "deny"),
        ("gh pr merge 41 --admin --squash", "develop", "deny"),
        ("gh pr merge --squash", "develop", "deny"),
        ("gh pr merge 41 42 --squash", "develop", "deny"),
    ],
)
def test_merge_needs_auto_mode_and_a_develop_base(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    command: str,
    base: str,
    expected: str,
) -> None:
    lock = tmp_path / "auto-run.lock"
    lock.write_text("x", encoding="utf-8")
    guard = load_guard(monkeypatch, lock)
    monkeypatch.setattr(guard, "pr_base_branch", lambda _number: base)
    assert run_guard(guard, command, capsys) == expected


@pytest.mark.parametrize(
    "command",
    [
        "echo x > .claude/auto-run.lock",
        "touch .claude/auto-run.lock",
        "python -c \"open('.claude/auto-run.lock','w')\"",
    ],
)
def test_agents_cannot_create_the_auto_lock(command: str) -> None:
    assert decision("guard_bash.py", {"command": command}) == "deny"
    assert decision("guard_files.py", {"file_path": str(ROOT / ".claude/auto-run.lock")}) == "deny"


def test_auto_mode_prompt_hook_creates_and_removes_the_lock(tmp_path: Path) -> None:
    lock = tmp_path / "auto-run.lock"
    env = {**os.environ, "ZYROX_AUTO_LOCK": str(lock)}

    def prompt(text: str) -> None:
        subprocess.run(  # noqa: S603
            [sys.executable, str(HOOKS / "auto_mode.py")],
            input=json.dumps({"prompt": text}),
            capture_output=True,
            text=True,
            env=env,
            check=True,
        )

    prompt("please run task M4.5 and also auto")
    assert not lock.exists()
    prompt("/run-task auto")
    assert lock.exists()
    prompt("/run-task M4.5")
    assert not lock.exists()
    prompt("  /run-task   auto  ")
    assert lock.exists()
