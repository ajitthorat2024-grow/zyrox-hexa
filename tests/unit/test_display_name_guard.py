"""The product shows one name, "MailDesk AI" (rename plan, PR 1).

Code, package, env var, bucket and docker names stay `zyrox` on purpose, so only the old
display-name variants are forbidden in app files.
"""

import re
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).parents[2]

# Old display names. Lowercase identifiers (`zyrox`, `src/zyrox`) and env names
# (`ZYROX_AUTO_LOCK`, `ZYROX_TEST_SECRET`, `ZYROX_NOT_SET`) do not match any of these.
FORBIDDEN = [
    re.compile(r"Zyrox Hexa"),
    re.compile(r"\bHexa\b"),
    re.compile(r"ZYROX AI"),
    re.compile(r"Zyrox AI"),
    re.compile(r"ZYROX API"),
    re.compile(r"\bZyrox\b"),  # capitalised word; ZYROX_X and zyrox are not matched
    re.compile(r"\bZYROX\b"),  # shouting word; ZYROX_AUTO_LOCK is not matched (underscore)
    re.compile(r"zyroxai\.in"),
]
SCANNED_PREFIXES = ("apps/", "src/")
SCANNED_FILES = ("pyproject.toml", "openapi.json")
SKIP_SUFFIXES = (".png", ".ico", ".woff", ".woff2", ".jpg", ".jpeg", ".gif", ".lock")
SKIP_NAMES = ("package-lock.json", "uv.lock")


def tracked_files() -> list[str]:
    git = shutil.which("git") or "git"
    out = subprocess.run(  # noqa: S603
        [git, "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout.splitlines()
    return [
        f
        for f in out
        if (f.startswith(SCANNED_PREFIXES) or f in SCANNED_FILES)
        and not f.endswith(SKIP_SUFFIXES)
        and Path(f).name not in SKIP_NAMES
        and (ROOT / f).is_file()  # a file deleted in the working tree is fine
    ]


def test_the_scan_covers_app_files() -> None:
    files = tracked_files()
    assert "apps/api/main.py" in files
    assert "src/zyrox/auth/totp.py" in files
    assert "pyproject.toml" in files and "openapi.json" in files
    assert any(f.startswith("apps/dashboard/src/") for f in files)


def test_no_old_display_name_appears_in_app_files() -> None:
    hits = []
    for name in tracked_files():
        text = (ROOT / name).read_text(encoding="utf-8", errors="ignore")
        for number, line in enumerate(text.splitlines(), start=1):
            for pattern in FORBIDDEN:
                if pattern.search(line):
                    hits.append(f"{name}:{number}: {pattern.pattern}")
    assert hits == []


def test_the_guard_ignores_identifiers_and_env_names_that_must_stay() -> None:
    allowed = [
        "from zyrox.auth import totp",
        'logger = logging.getLogger("zyrox.worker")',
        "src/zyrox/common/db.py",
        "ZYROX_AUTO_LOCK=1",
        "ZYROX_TEST_SECRET",
        "ZYROX_NOT_SET",
        "bucket zyrox-local",
        "container zyrox-postgres",
    ]
    for line in allowed:
        assert not any(p.search(line) for p in FORBIDDEN), line


def test_the_guard_catches_every_old_variant() -> None:
    for bad in ("Zyrox Hexa", "Hexa", "ZYROX AI", "Zyrox AI", "ZYROX API", "zyroxai.in"):
        assert any(p.search(f"Welcome to {bad} today") for p in FORBIDDEN), bad
