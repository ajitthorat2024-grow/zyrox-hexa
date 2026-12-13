"""Hardening: a prompt placeholder is either trusted data on the allow-list or listed `untrusted`.

A new `{{placeholder}}` in prompts/*.yaml that could carry mail text must be declared `untrusted`
(so the client masks personal data in it). Adding a name to ALLOWED needs a reviewer to confirm
the value is never taken from mail, a customer record or a person.
"""

import re
from pathlib import Path
from typing import Any

import pytest
import yaml

PROMPTS = sorted((Path(__file__).resolve().parents[2] / "prompts").glob("*.yaml"))
PLACEHOLDER = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}")
# Trusted, non-mail data: our own settings and constants.
ALLOWED = {
    "tenant_name",  # the tenant's company name, from our tenants table
    "mailbox_kind",  # a fixed sentence per mailbox type
    "topics",  # topic names and descriptions set by the tenant admin
    "intents",  # a fixed list in code
    "today",  # an ISO date
    "note",  # ping.yaml only: a fixed health-check string from scripts/llm_check.py, fenced
}


def used(raw: dict[str, Any]) -> set[str]:
    return set(PLACEHOLDER.findall(f"{raw['system']}\n{raw['user']}"))


def test_there_are_prompt_files_to_check() -> None:
    assert {p.stem for p in PROMPTS} >= {"classify", "assist", "ping"}


@pytest.mark.parametrize("path", PROMPTS, ids=lambda p: p.stem)
def test_every_placeholder_is_allow_listed_or_untrusted(path: Path) -> None:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    untrusted = set(raw.get("untrusted", []))
    unsafe = sorted(used(raw) - ALLOWED - untrusted)
    assert unsafe == [], f"{path.name}: placeholders neither allow-listed nor untrusted: {unsafe}"


@pytest.mark.parametrize("path", PROMPTS, ids=lambda p: p.stem)
def test_untrusted_names_are_real_placeholders_and_not_also_trusted(path: Path) -> None:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    untrusted = set(raw.get("untrusted", []))
    assert untrusted <= used(raw)
    assert untrusted.isdisjoint(ALLOWED)


def test_the_two_mail_prompts_declare_the_email_untrusted() -> None:
    for name in ("classify", "assist"):
        raw = yaml.safe_load((PROMPTS[0].parent / f"{name}.yaml").read_text(encoding="utf-8"))
        assert "email" in raw["untrusted"]


def test_the_check_would_catch_a_new_unlisted_placeholder() -> None:
    raw: dict[str, Any] = {
        "system": "Hi {{tenant_name}}",
        "user": "{{email}} {{customer_notes}}",
        "untrusted": [],
    }
    assert sorted(used(raw) - ALLOWED - set(raw["untrusted"])) == ["customer_notes", "email"]
