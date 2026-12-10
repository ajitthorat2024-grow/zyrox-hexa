"""PreToolUse hook for Bash: blocks the commands this project never allows an agent to run.

Claude Code sends the tool call as JSON on stdin. To block, we print a JSON "deny" (or "ask")
decision; to allow, we print nothing and the normal permission rules in settings.json apply.
Standard library only, so it runs the same on Windows (Git Bash) and Linux.
"""

from __future__ import annotations

import json
import re
import shlex
import subprocess
import sys

PROTECTED = {"main", "master"}
GATE_TOOLS = re.compile(
    r"\b(semgrep|pytest|ruff|mypy|eslint|tsc|pip-audit|gitleaks|run_gates)\b|make (lint|test)"
)
SECRET_PATH = re.compile(
    r"(^|[\s/\\'\"=])(\.env(\.local|\.production|\.prod)?|\.secrets[/\\][^\s]*)(?=$|[\s'\"])"
)
READERS = re.compile(
    r"^(cat|type|more|less|head|tail|bat|nl|strings|xxd|od|get-content|gc|sed|awk|grep|rg|cp|scp|base64)$",
    re.I,
)
REAL_MAIL = re.compile(r"\.(eml|mbox|msg|pst|emlx)$", re.I)


def decide(decision: str, reason: str) -> None:
    print(
        json.dumps(
            {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": decision,
                    "permissionDecisionReason": reason,
                }
            }
        )
    )
    sys.exit(0)


def current_branch() -> str:
    done = subprocess.run(
        ["git", "rev-parse", "--abbrev-ref", "HEAD"],  # noqa: S607
        capture_output=True,
        text=True,
        check=False,
    )
    return done.stdout.strip()


def words(segment: str) -> list[str]:
    try:
        return shlex.split(segment, posix=True)
    except ValueError:
        return segment.split()


def check_git(argv: list[str]) -> None:
    # Drop global options such as `-C path` or `-c key=value` to find the subcommand.
    rest = argv[1:]
    while rest and rest[0].startswith("-"):
        rest = rest[2:] if rest[0] in ("-C", "-c") else rest[1:]
    if not rest:
        return
    sub, args = rest[0], rest[1:]
    if any(a == "--no-verify" or (a == "-n" and sub == "commit") for a in args):
        decide("deny", "Do not skip the git hooks (--no-verify). Fix what they report.")
    if sub == "push":
        if any(
            a in ("-f", "--force", "--force-with-lease", "--mirror", "--all", "--delete", "-d")
            or a.startswith(("--force", "+"))
            for a in args
        ):
            decide("deny", "Force pushes, deletes and --all/--mirror pushes are not allowed.")
        targets = [a for a in args if not a.startswith("-")][1:]  # after the remote name
        for target in targets:
            dest = target.split(":")[-1].removeprefix("refs/heads/")
            if dest in PROTECTED:
                decide(
                    "deny",
                    "Only Ajit merges into main, through a reviewed PR. "
                    "Push a feat/, fix/ or chore/ branch.",
                )
        if not targets and current_branch() in PROTECTED:
            decide(
                "deny",
                "You are on main. Create a feature branch (git switch -c feat/...) and push that.",
            )
    if (
        sub in ("commit", "merge", "rebase", "cherry-pick", "am", "revert")
        and current_branch() in PROTECTED
    ):
        decide("deny", f"`git {sub}` on main is not allowed. Switch to a feature branch first.")
    if sub == "add":
        if "-f" in args or "--force" in args:
            decide(
                "deny", "`git add -f` would add ignored files (secrets, real mail). Not allowed."
            )
        for a in args:
            low = a.replace("\\", "/").lower()
            if SECRET_PATH.search(" " + a) or low.startswith((".secrets", "local-mail")):
                decide("deny", "Secrets and local mail must never be added to git.")
            if REAL_MAIL.search(low) and not low.startswith("tests/fixtures/emails/"):
                decide(
                    "deny",
                    "Mail files may only live in tests/fixtures/emails/ with fake data (ADR-0012).",
                )
    if sub == "reset" and "--hard" in args:
        decide("ask", "`git reset --hard` throws away uncommitted work. Ask Ajit first.")
    if sub == "clean" and any(a.startswith("-") and "f" in a for a in args):
        decide("ask", "`git clean -f` deletes untracked files. Ask Ajit first.")


def check(command: str) -> None:
    # 1. A gate piped into another program hides its exit code (CLAUDE.md "How to work").
    if (
        "|" in command.replace("||", "")
        and GATE_TOOLS.search(command)
        and "pipefail" not in command
    ):
        decide(
            "deny",
            "Never pipe a gate (semgrep, pytest, ruff, mypy, lint, tests) into grep/tail/head: "
            "the pipe hides its exit code. Run `uv run python -m scripts.run_gates` "
            "or run the tool alone and read its exit code.",
        )
    for segment in re.split(r"&&|\|\||;|\||\n|&(?!>)", command):
        argv = words(segment.strip())
        while argv and "=" in argv[0] and not argv[0].startswith("-"):
            argv = argv[1:]  # leading VAR=value
        while argv and argv[0] in (
            "sudo",
            "command",
            "builtin",
            "nohup",
            "time",
            "nice",
            "timeout",
            "env",
        ):
            argv = argv[1:] if argv[0] != "timeout" else argv[2:]
        if not argv:
            continue
        program = argv[0].replace("\\", "/").split("/")[-1].lower().removesuffix(".exe")
        if program == "git":
            check_git(argv)
        if program == "gh":
            joined = " ".join(argv[1:])
            if joined.startswith("pr merge") or re.search(
                r"/pulls/\d+/merge|auto_merge|/merges\b", joined
            ):
                decide("deny", "Agents never merge PRs. Ajit merges after review.")
            if re.search(r"rulesets|branches/[^ ]+/protection", joined) and re.search(
                r"-X\s*(PUT|PATCH|DELETE|POST)|--method", joined
            ):
                decide("deny", "Branch protection and rulesets are changed only by Ajit.")
        if READERS.match(program) and any(SECRET_PATH.search(" " + a) for a in argv[1:]):
            decide(
                "deny",
                "Secret files (.env, .secrets/) are never read by agents. "
                "Use .env.example for names.",
            )
        if program == "docker" and "down" in argv and ("-v" in argv or "--volumes" in argv):
            decide(
                "ask", "`docker compose down --volumes` deletes the local database. Ask Ajit first."
            )
        if program in ("rm", "remove-item", "del", "rmdir", "rd") and any(
            a in ("-rf", "-fr", "-r", "-Recurse", "/s") for a in argv
        ):
            decide("ask", "Recursive delete. Ask Ajit first.")


def main() -> None:
    try:
        data = json.load(sys.stdin)
    except json.JSONDecodeError:
        return
    command = str(data.get("tool_input", {}).get("command", ""))
    if command:
        check(command)


if __name__ == "__main__":
    main()
