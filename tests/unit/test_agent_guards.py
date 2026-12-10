"""The guard hooks in .claude/hooks/ block what agents must never do, and allow the rest."""

import json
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
