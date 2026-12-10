"""PostToolUse hook for Edit/Write: format a changed Python file and report lint errors to Claude.

Exit code 2 sends stderr back to Claude so it fixes the problem straight away. Other files and
missing tools are ignored (the full gates still run before every commit).
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path


def main() -> None:
    try:
        data = json.load(sys.stdin)
    except json.JSONDecodeError:
        return
    raw = str(data.get("tool_input", {}).get("file_path", ""))
    if not raw.endswith(".py") or not Path(raw).is_file():
        return
    ruff = shutil.which("ruff")
    base = [ruff] if ruff else [shutil.which("uv") or "uv", "run", "--no-sync", "ruff"]
    subprocess.run([*base, "format", "--quiet", raw], capture_output=True, check=False)  # noqa: S603
    done = subprocess.run(  # noqa: S603
        [*base, "check", "--fix", "--quiet", "--output-format", "concise", raw],
        capture_output=True,
        text=True,
        check=False,
    )
    if done.returncode not in (0, 2) and done.stdout.strip():  # 2 = ruff itself failed: ignore
        print(
            "ruff found problems in the file you just changed:\n" + done.stdout.strip()[-3000:],
            file=sys.stderr,
        )
        sys.exit(2)


if __name__ == "__main__":
    main()
