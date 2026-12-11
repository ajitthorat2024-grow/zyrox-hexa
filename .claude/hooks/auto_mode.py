"""UserPromptSubmit hook: switches autonomous mode on and off, from what Ajit types.

`/run-task auto` writes `.claude/auto-run.lock` (git-ignored). Any other `/run-task ...` prompt
removes it. While the lock is under 24 hours old, guard_bash.py lets agents push `develop` and
merge PRs whose base is `develop`. Agents cannot create the lock (guard_bash.py and guard_files.py
refuse), because only a prompt typed by Ajit reaches this hook. Standard library only.
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

LOCK = Path(
    os.environ.get("ZYROX_AUTO_LOCK") or Path(__file__).resolve().parents[1] / "auto-run.lock"
)


def main() -> None:
    try:
        data = json.load(sys.stdin)
    except json.JSONDecodeError:
        return
    prompt = str(data.get("prompt", ""))
    if re.match(r"\s*/run-task\s+auto\b", prompt):
        LOCK.write_text("auto mode started by /run-task auto\n", encoding="utf-8")
    elif re.match(r"\s*/run-task\b", prompt):
        LOCK.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
