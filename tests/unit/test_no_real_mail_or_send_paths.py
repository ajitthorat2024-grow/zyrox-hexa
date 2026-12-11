"""Guards for the live-mailbox test period (ADR-0012): no stray send paths, no real mail in git."""

import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SEND_CALLS = re.compile(
    r"smtplib|aiosmtplib|\.sendmail\(|\.send_message\(|messages/send|drafts/send|"
    r"users\(\)\.messages\(\)\.send|\bSMTP\(",
)
MAIL_FILES = (".eml", ".mbox", ".msg", ".pst", ".emlx")
# Reserved or documentation domains only; a real provider's address means real mail.
SAFE_DOMAIN = re.compile(r"(\.test|\.example|\.invalid|\.localhost|(^|\.)example\.(com|org|net))$")
ADDRESS = re.compile(rb"[A-Za-z0-9._%+-]+@([A-Za-z0-9.-]+\.[A-Za-z]{2,})")


def tracked() -> list[Path]:
    out = subprocess.run(
        ["git", "ls-files", "-z"],  # noqa: S607
        cwd=ROOT,
        capture_output=True,
        check=True,
    ).stdout
    return [ROOT / name for name in out.decode().split("\0") if name]


def test_only_the_effects_package_may_use_a_send_call() -> None:
    offenders = [
        str(path.relative_to(ROOT))
        for folder in ("src", "apps")
        for path in (ROOT / folder).rglob("*.py")
        if "node_modules" not in path.parts
        and "effects" not in path.parts
        and SEND_CALLS.search(path.read_text(encoding="utf-8"))
    ]
    assert offenders == [], "outgoing mail must go through zyrox.effects.dispatch"


def test_no_mail_files_are_tracked_outside_the_fixture_folder() -> None:
    fixtures = ROOT / "tests" / "fixtures" / "emails"
    stray = [
        str(p.relative_to(ROOT))
        for p in tracked()
        if p.suffix.lower() in MAIL_FILES and fixtures not in p.parents
    ]
    assert stray == []


def test_fixture_mail_uses_only_reserved_example_domains() -> None:
    bad: list[str] = []
    for path in (ROOT / "tests" / "fixtures").rglob("*"):
        if path.is_file():
            for domain in ADDRESS.findall(path.read_bytes()):
                if not SAFE_DOMAIN.search(domain.decode().lower()):
                    bad.append(f"{path.name}: {domain.decode()}")
    assert bad == []


def test_local_mail_and_secret_folders_are_ignored_by_git() -> None:
    ignored = (ROOT / ".gitignore").read_text(encoding="utf-8")
    for entry in (".secrets/", ".env", "*.eml", "*.mbox", "local-mail/"):
        assert entry in ignored.splitlines(), entry
