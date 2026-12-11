---
name: run-all-gates
description: Run every quality gate (ruff, mypy, pytest, Semgrep, migrations, dashboard, API client, pip-audit) and check each exit code directly. Use before every commit, after every fix, and whenever someone asks "are the tests green?".
argument-hint: "[--full]"
---

# Run all gates

One command runs every gate as a separate process with no pipe, records each exit code and writes `.claude/reports/gates-latest.md`.

## Quick (while coding)
```
uv run python -m scripts.run_gates
```
ruff format, ruff lint, mypy --strict, unit tests, Semgrep, and the dashboard checks if a dashboard file changed.

## Full (before every PR; this is what CI runs, minus the browser sign-in test)
1. The stack must be up: `docker compose ps`. If Postgres is not running: `make up` then `make migrate`.
2. **Stop the worker** while database tests run, or it takes the test jobs. The script refuses to run if it is up. Ajit allows stopping and restarting the dev worker for gate runs every time, without asking: find it with `Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match '-m apps\.worker' }`, stop only those `-m apps.worker` processes, and restart it with `make worker` after the gates.
3. Run:
   ```
   uv run python -m scripts.run_gates --full
   ```
   Adds: the CI python job's test run with no database reachable (65% coverage floor), then all tests on the real database with the 90% coverage floor, migration apply-undo-apply (if a migration changed), API client drift check, dashboard checks and Playwright screen tests (if the dashboard changed), pip-audit.

## Reading the result
- Exit code 0 and `ALL GATES PASSED`: done.
- Anything else: open `.claude/reports/gates-latest.md`. Each failed gate has its exit code and the last 60 lines of output.
- `MISSING` means a tool is not installed. That is a failure, not a pass.
- "Check by hand" lists added lines that contain an email address outside the test domains. Look at each one; replace real addresses with `*.example` or `*.test`.

## Never
- Never pipe a gate into `grep`, `tail` or `head` (the pipe hides the exit code; the Bash hook blocks it).
- Never silence a finding with `noqa`, `type: ignore`, `nosemgrep` or by skipping a test. Fix it.

Running one gate by hand is fine for speed, for example `uv run pytest tests/unit/test_classify.py -q`, as long as you read its exit code. CI on the PR is still the final word.
