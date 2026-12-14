"""RED-AUDIT PR e: demo data uses reserved domains only, and the decisions log matches ADR-0023.

Written from the plan (PR e), ADR-0012 and CLAUDE.md rule 5, not from the code.
"""

import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[2]
SCANNED = ("apps/dashboard/src/mocks", "apps/dashboard/e2e", "tests/fixtures")
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+)")
# Common real mailbox providers. Invented business domains (acmeretail.in, luckydraw.biz) and
# reserved ones (*.example, *.test, example.com) are allowed.
REAL_MAIL = re.compile(
    r"(?:^|\.)(?:gmail\.com|googlemail\.com|outlook\.com|hotmail\.[a-z.]+|yahoo\.[a-z.]+"
    r"|icloud\.com|proton[a-z]*\.[a-z.]+|pm\.me|rediffmail\.com)$",
    re.IGNORECASE,
)


def tracked_files() -> list[Path]:
    git = shutil.which("git") or "git"
    out = subprocess.run(  # noqa: S603
        [git, "ls-files", "-z", "--", *SCANNED],
        cwd=ROOT,
        capture_output=True,
        check=True,
    ).stdout.decode("utf-8")
    return [ROOT / p for p in out.split("\0") if p]


def real_domain_hits() -> list[str]:
    hits: list[str] = []
    for path in tracked_files():
        text = path.read_text(encoding="utf-8", errors="ignore")
        for number, line in enumerate(text.splitlines(), start=1):
            for match in EMAIL.finditer(line):
                if REAL_MAIL.search(match.group(1)):
                    hits.append(f"{path.relative_to(ROOT).as_posix()}:{number}: {match.group(1)}")
    return hits


def test_the_scan_sees_the_dashboard_mocks_and_the_e2e_files() -> None:
    names = {p.relative_to(ROOT).as_posix() for p in tracked_files()}
    assert "apps/dashboard/src/mocks/seed.ts" in names
    assert any(n.startswith("apps/dashboard/e2e/") for n in names)


@pytest.mark.parametrize(
    "domain",
    [
        "gmail.com",
        "mail.gmail.com",
        "googlemail.com",
        "outlook.com",
        "yahoo.in",
        "yahoo.co.uk",
        "hotmail.com",
        "icloud.com",
        "protonmail.com",
        "proton.me",
        "rediffmail.com",
    ],
)
def test_the_real_domain_matcher_flags_common_mail_providers(domain: str) -> None:
    assert REAL_MAIL.search(domain)


@pytest.mark.parametrize(
    "domain",
    [
        "example.com",
        "mail.example.test",
        "acme.example",
        "acmeretail.in",
        "b.test",
        "luckydraw.biz",
    ],
)
def test_the_real_domain_matcher_allows_reserved_and_invented_domains(domain: str) -> None:
    assert not REAL_MAIL.search(domain)


def test_dashboard_mocks_and_e2e_fixtures_use_no_real_mail_domain() -> None:
    hits = real_domain_hits()
    assert not hits, "real mail domains (ADR-0012), use *.example.test:\n" + "\n".join(hits)


def test_the_m4_5_privacy_row_says_the_lookup_cache_is_in_process() -> None:
    log = (ROOT / "docs" / "decisions-log.md").read_text(encoding="utf-8")
    rows = [r for r in log.splitlines() if r.startswith("| 2026-12-11 | M4.5 | Privacy")]
    assert len(rows) == 1
    row = rows[0].lower()
    assert "in-process" in row
    assert "valkey" not in row
