"""Static checks on migration files (the full run is `make migrate-roundtrip`)."""

import re
from pathlib import Path

import pytest

VERSIONS = Path(__file__).resolve().parents[2] / "migrations" / "versions"
FILES = sorted(VERSIONS.glob("*.py"))


@pytest.mark.parametrize("path", FILES, ids=lambda p: p.name)
def test_migration_can_be_rolled_back(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    match = re.search(r"def downgrade\(\)[^:]*:\s*\n(?P<body>(?:[ \t]+.*\n?|\n)*)", text)
    assert match, f"{path.name} has no downgrade()"
    body = match["body"].strip()
    assert body not in ("", "pass", "..."), f"{path.name}: downgrade() does nothing"
    assert "NotImplementedError" not in body, f"{path.name}: downgrade() is not implemented"


def test_migration_files_are_found_or_none_exist_yet() -> None:
    assert VERSIONS.is_dir()
