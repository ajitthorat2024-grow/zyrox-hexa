"""PreToolUse hook for Edit/Write: keeps secrets, real mail and the guard rails themselves safe."""

from __future__ import annotations

import json
import re
import sys

REAL_MAIL = re.compile(r"\.(eml|mbox|msg|pst|emlx)$", re.I)
ALLOWED_ENV = {".env.example", ".env.development"}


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


def main() -> None:
    try:
        data = json.load(sys.stdin)
    except json.JSONDecodeError:
        return
    tool_input = data.get("tool_input", {})
    raw = str(tool_input.get("file_path") or tool_input.get("notebook_path") or "")
    if not raw:
        return
    path = raw.replace("\\", "/")
    cwd = str(data.get("cwd", "")).replace("\\", "/").rstrip("/")
    rel = path[len(cwd) + 1 :] if cwd and path.lower().startswith(cwd.lower() + "/") else path
    name = rel.split("/")[-1]
    parts = rel.lower().split("/")

    if name == "auto-run.lock":
        decide("deny", "Only Ajit's `/run-task auto` prompt starts auto mode. Do not write this.")
    if name.startswith(".env") and name not in ALLOWED_ENV:
        decide(
            "deny",
            "Agents never write .env files. Put new setting names in .env.example and tell Ajit.",
        )
    if ".secrets" in parts or "local-mail" in parts:
        decide("deny", "Secrets and local mail folders are off limits to agents.")
    if REAL_MAIL.search(name) and not rel.lower().startswith("tests/fixtures/emails/"):
        decide(
            "deny",
            "Mail files go only in tests/fixtures/emails/, "
            "with *.example or *.test addresses (ADR-0012).",
        )
    if (
        rel.startswith(".claude/settings")
        or rel.startswith(".claude/hooks/")
        or rel.startswith(".github/workflows/")
    ):
        decide("ask", "This file controls the safety rules or CI. Ajit must approve this change.")


if __name__ == "__main__":
    main()
