"""Run every quality gate, check each exit code directly, and write one report.

    uv run python -m scripts.run_gates            # quick: lint, types, unit tests, Semgrep
    uv run python -m scripts.run_gates --full     # everything CI runs that works on a laptop

Full mode also runs the CI python job's test step with no database reachable (coverage 65),
before the real-database run (coverage 90).

Used by the tester agent and the `run-all-gates` skill (`.claude/`). Each gate runs as its own
process with no shell and no pipe, so a failing tool can never look like a pass. The report goes
to `.claude/reports/gates-latest.md` (ignored by git). It holds file names, line numbers and tool
messages only; the real-mail check prints where an address is, never the address itself.

Exit code 0 means every gate passed. Anything else means at least one gate failed or a tool is
missing, and the report says which.
"""

from __future__ import annotations

import argparse
import os
import platform
import re
import shutil
import subprocess
import sys
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPORT = ROOT / ".claude" / "reports" / "gates-latest.md"
SEMGREP = "semgrep@1.187.0"
PIP_AUDIT = "pip-audit@2.9.0"
TAIL_LINES = 60
GATE_TIMEOUT_S = 45 * 60

# Coverage floor of the CI "python" job (.github/workflows/ci.yml, step "Tests, and a coverage
# floor"). A unit test fails if the two differ. CI has no database, so the local copy of that run
# points the database at a closed port and empties REQUIRE_DB (an empty value overrides an
# inherited REQUIRE_DB=1 because run_gate merges gate.env over os.environ).
CI_COVERAGE_FLOOR = 65
NO_DB_GATE_NAME = f"pytest (no database, as CI python job, coverage {CI_COVERAGE_FLOOR})"
NO_DB_ENV = {
    "DATABASE_URL": "postgresql+psycopg://app:x@127.0.0.1:1/platform",
    "MIGRATION_DATABASE_URL": "postgresql+psycopg://owner:x@127.0.0.1:1/platform",
    "REQUIRE_DB": "",
}

# Same rule as tests/unit/test_no_real_mail_or_send_paths.py: only reserved domains are safe.
SAFE_DOMAIN = re.compile(r"(\.test|\.example|\.invalid|\.localhost|(^|\.)example\.(com|org|net))$")
# An address needs a clean start (not code like `)@x` or `a.b@c`) and a clean end (not `@np.array(`
# or `@y.T[`); a sentence-ending dot after the domain is still an address.
ADDRESS = re.compile(
    r"(?<![A-Za-z0-9._%+@)\]-])[A-Za-z0-9._%+-]+@([A-Za-z0-9.-]+\.[A-Za-z]{2,})"
    r"(?![A-Za-z0-9_(\[@-]|\.[A-Za-z_])"
)
# Last label of a real domain: two letters (country) or a common generic one. Code such as
# `a@b.attr.more` ends in neither. Residual risk: an address at a rare generic domain is missed.
GENERIC_TLDS = frozenset(
    [
        "com",
        "org",
        "net",
        "edu",
        "gov",
        "mil",
        "int",
        "info",
        "biz",
        "name",
        "pro",
        "app",
        "dev",
        "io",
        "ai",
        "xyz",
        "online",
        "site",
        "tech",
        "store",
        "cloud",
        "email",
    ]
)


def unsafe_domains(line: str) -> list[str]:
    """Domains of addresses in one line that are not reserved test domains (ADR-0012)."""
    if line.lstrip().startswith("@"):  # a decorator
        return []
    found = []
    for match in ADDRESS.finditer(line):
        domain = match.group(1).lower()
        last = domain.rsplit(".", 1)[-1]
        if (len(last) == 2 or last in GENERIC_TLDS) and not SAFE_DOMAIN.search(domain):
            found.append(domain)
    return found


@dataclass
class Gate:
    name: str
    commands: list[list[str]]
    env: dict[str, str] = field(default_factory=dict)


@dataclass
class Result:
    name: str
    status: str  # PASS, FAIL, MISSING, SKIP
    exit_code: int | None
    seconds: float
    tail: str = ""
    note: str = ""


def changed_files(base: str) -> list[str] | None:
    """Files changed against `base`, plus uncommitted and untracked ones. None if unknown."""
    names: set[str] = set()
    for args in (
        ["git", "diff", "--name-only", f"{base}...HEAD"],
        ["git", "diff", "--name-only", "HEAD"],
        ["git", "ls-files", "--others", "--exclude-standard"],
    ):
        done = subprocess.run(args, cwd=ROOT, capture_output=True, text=True, check=False)  # noqa: S603
        if done.returncode != 0:
            return None
        names.update(line.strip() for line in done.stdout.splitlines() if line.strip())
    return sorted(names)


def touches(files: list[str] | None, *prefixes: str) -> bool:
    return files is None or any(name.startswith(prefixes) for name in files)


def plan_gates(full: bool, files: list[str] | None) -> tuple[list[Gate], list[Result]]:
    """The gates to run, and the ones skipped with the reason."""
    gates = [
        Gate("ruff format", [["uv", "run", "ruff", "format", "--check", "."]]),
        Gate("ruff lint", [["uv", "run", "ruff", "check", "."]]),
        Gate("mypy --strict", [["uv", "run", "mypy"]]),
        Gate(
            "semgrep",
            [
                [
                    *("uvx", SEMGREP, "scan", "--config", "p/default", "--error"),
                    *("--metrics=off", "--exclude", "reference", "--exclude", "design"),
                ]
            ],
        ),
    ]
    skipped: list[Result] = []
    if full:
        gates.append(
            Gate(
                NO_DB_GATE_NAME,
                [["uv", "run", "pytest", "-q", "--cov", f"--cov-fail-under={CI_COVERAGE_FLOOR}"]],
                env=dict(NO_DB_ENV),
            )
        )
        gates.append(
            Gate(
                "pytest (all, real database, coverage 90)",
                [["uv", "run", "pytest", "-q", "--cov", "--cov-fail-under=90"]],
                env={"REQUIRE_DB": "1"},
            )
        )
    else:
        gates.append(Gate("pytest (unit)", [["uv", "run", "pytest", "tests/unit", "-q"]]))

    if full and touches(files, "migrations/", "src/zyrox/common/migrations"):
        gates.append(
            Gate(
                "migrations apply, undo, apply",
                [["uv", "run", "python", "-m", "scripts.migrate_roundtrip"]],
            )
        )
    elif full:
        skipped.append(
            Result("migrations apply, undo, apply", "SKIP", None, 0, note="no migration changed")
        )

    dashboard_changed = touches(files, "apps/dashboard/")
    api_changed = touches(files, "apps/api/", "src/")
    if full or dashboard_changed:
        pnpm = ["pnpm", "--dir", "apps/dashboard"]
        gates += [
            Gate("dashboard lint", [[*pnpm, "lint"]]),
            Gate("dashboard typecheck", [[*pnpm, "typecheck"]]),
            Gate("dashboard format", [[*pnpm, "format:check"]]),
        ]
    else:
        skipped.append(
            Result("dashboard checks", "SKIP", None, 0, note="no dashboard file changed")
        )
    if full and (dashboard_changed or api_changed):
        gates.append(
            Gate(
                "API client matches the API",
                [
                    ["uv", "run", "python", "-m", "scripts.export_openapi"],
                    ["pnpm", "--dir", "apps/dashboard", "openapi"],
                    [
                        "git",
                        "diff",
                        "--exit-code",
                        "--",
                        "openapi.json",
                        "apps/dashboard/src/api/schema.ts",
                    ],
                ],
            )
        )
    if full and dashboard_changed:
        gates.append(
            Gate(
                "dashboard screen tests (Playwright, mock data)",
                [["pnpm", "--dir", "apps/dashboard", "e2e"]],
            )
        )
    if full:
        gates.append(
            Gate(
                "pip-audit",
                [
                    [
                        "uv",
                        "export",
                        "--locked",
                        "--no-hashes",
                        "--no-emit-project",
                        "-o",
                        ".claude/reports/requirements-audit.txt",
                    ],
                    [
                        "uvx",
                        PIP_AUDIT,
                        "-r",
                        ".claude/reports/requirements-audit.txt",
                        "--no-deps",
                        "--disable-pip",
                    ],
                ],
            )
        )
    return gates, skipped


def resolve(command: Sequence[str]) -> list[str] | None:
    """Full path of the program (needed for .cmd shims such as pnpm on Windows)."""
    program = shutil.which(command[0])
    return None if program is None else [program, *command[1:]]


def run_gate(gate: Gate) -> Result:
    started = time.monotonic()
    env = {**os.environ, **gate.env}
    for command in gate.commands:
        argv = resolve(command)
        if argv is None:
            return Result(gate.name, "MISSING", None, 0, note=f"`{command[0]}` is not installed")
        try:
            done = subprocess.run(  # noqa: S603 (fixed argument lists, no shell)
                argv,
                cwd=ROOT,
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=GATE_TIMEOUT_S,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return Result(gate.name, "FAIL", None, time.monotonic() - started, note="timed out")
        if done.returncode != 0:
            output = (done.stdout + "\n" + done.stderr).strip().splitlines()
            return Result(
                gate.name,
                "FAIL",
                done.returncode,
                time.monotonic() - started,
                tail="\n".join(output[-TAIL_LINES:]),
                note=" ".join(command[:4]),
            )
    return Result(gate.name, "PASS", 0, time.monotonic() - started)


def real_mail_warnings(base: str) -> list[str]:
    """Added lines with an address at a non-reserved domain, as `file:line` only."""
    found: list[str] = []
    for args in (["git", "diff", "-U0", f"{base}...HEAD"], ["git", "diff", "-U0", "HEAD"]):
        done = subprocess.run(  # noqa: S603 (fixed git arguments, no shell)
            args,
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        current, line_no = "", 0
        for line in done.stdout.splitlines():
            if line.startswith("+++ "):
                current = line[6:] if line.startswith("+++ b/") else ""
            elif line.startswith("@@"):
                match = re.search(r"\+(\d+)", line)
                line_no = int(match.group(1)) if match else 0
            elif line.startswith("+") and current:
                if unsafe_domains(line[1:]):
                    found.append(f"{current}:{line_no}")
                line_no += 1
    return sorted(set(found))


WORKER_ARGS = re.compile(r"\s-m\s+apps\.worker(\s|$)")
PYTHON_PROGRAM = re.compile(r'^(?:"[^"]*"|\S+)')


def is_worker_command(command_line: str) -> bool:
    """True only if the process itself is `python -m apps.worker`.

    A shell, `nohup` or editor wrapper whose command text merely contains `apps.worker` is not
    the worker, so the program (first word) must be Python.
    """
    text = command_line.strip()
    program = PYTHON_PROGRAM.match(text)
    if program is None:
        return False
    name = re.split(r"[\\/]", program.group(0).strip('"'))[-1].lower()
    return re.fullmatch(r"python[\d.]*(\.exe)?", name) is not None and bool(
        WORKER_ARGS.search(text)
    )


def worker_is_running() -> bool | None:
    """True if a real `python -m apps.worker` process is running. None if we cannot tell."""
    if platform.system() == "Windows":
        query = (
            "Get-CimInstance Win32_Process -Filter \"Name LIKE 'python%'\" | "
            "ForEach-Object { $_.CommandLine }"
        )
        argv = resolve(["powershell", "-NoProfile", "-Command", query])
    else:
        argv = resolve(["ps", "-eo", "args="])
    if argv is None:
        return None
    done = subprocess.run(  # noqa: S603 (fixed argument list, no shell)
        argv, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False
    )
    if done.returncode != 0:
        return None
    return any(is_worker_command(line) for line in done.stdout.splitlines())


def write_report(results: list[Result], warnings: list[str], full: bool) -> None:
    failed = [r for r in results if r.status in ("FAIL", "MISSING")]
    lines = [
        "# Gate report",
        "",
        f"Mode: {'full' if full else 'quick'}. Result: **{'FAILED' if failed else 'ALL PASSED'}**",
        "",
        "| Gate | Result | Exit code | Seconds | Note |",
        "| --- | --- | --- | --- | --- |",
    ]
    for r in results:
        code = "" if r.exit_code is None else str(r.exit_code)
        lines.append(f"| {r.name} | {r.status} | {code} | {r.seconds:.0f} | {r.note} |")
    if warnings:
        lines += [
            "",
            "## Check by hand: possible real email addresses (ADR-0012)",
            "",
            "Added lines with an address outside the reserved test domains. Use `*.example`,",
            "`*.test` or `example.com` in code and fixtures. Locations only:",
            "",
            *[f"- {w}" for w in warnings],
        ]
    for r in failed:
        lines += ["", f"## {r.name}", "", "```", r.tail or r.note, "```"]
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--full", action="store_true", help="everything, including database tests")
    parser.add_argument("--base", default="origin/main", help="branch to compare against")
    args = parser.parse_args(argv)

    files = changed_files(args.base)
    gates, results = plan_gates(args.full, files)
    if args.full and worker_is_running():
        results.append(
            Result(
                "worker stopped during database tests",
                "FAIL",
                None,
                0,
                note="`make worker` is running and would take the test jobs. Stop it, run again.",
            )
        )
    else:
        for gate in gates:
            result = run_gate(gate)
            results.append(result)
            print(f"{result.status:7} {gate.name} ({result.seconds:.0f}s)", flush=True)

    warnings = real_mail_warnings(args.base)
    write_report(results, warnings, args.full)
    failed = [r.name for r in results if r.status in ("FAIL", "MISSING")]
    print(f"\nReport: {REPORT.relative_to(ROOT)}")
    if warnings:
        print(f"Check by hand: {len(warnings)} added line(s) with a non-test email address.")
    print("FAILED: " + ", ".join(failed) if failed else "ALL GATES PASSED")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
