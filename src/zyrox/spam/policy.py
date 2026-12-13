"""The spam phrase rules, read from `policies/spam_phrases.yml` (ADR-0021, CLAUDE.md rule 9).

The file is data: groups of case-insensitive regular expressions, changed by pull request.
A bad file (duplicate id, broken pattern, empty group) is refused when it is loaded, never
half-applied.
"""

import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

POLICY_FILE = Path(__file__).resolve().parents[3] / "policies" / "spam_phrases.yml"


@dataclass(frozen=True)
class Rule:
    id: str
    pattern: str
    regex: re.Pattern[str]


@dataclass(frozen=True)
class Group:
    name: str
    rules: tuple[Rule, ...]


@dataclass(frozen=True)
class SpamPolicy:
    version: int
    groups: tuple[Group, ...]


def _rule(raw: Any, seen: set[str]) -> Rule:
    if not isinstance(raw, dict) or not isinstance(raw.get("id"), str):
        raise ValueError("each rule needs an id")
    rule_id, pattern = raw["id"], raw.get("pattern")
    if not rule_id or rule_id in seen:
        raise ValueError(f"rule id missing or repeated: {rule_id!r}")
    if not isinstance(pattern, str) or not pattern:
        raise ValueError(f"rule {rule_id} needs a pattern")
    try:
        regex = re.compile(pattern, re.IGNORECASE)
    except re.error as error:
        raise ValueError(f"rule {rule_id} has a broken pattern: {error}") from error
    if regex.search(""):
        raise ValueError(f"rule {rule_id} matches the empty string")
    seen.add(rule_id)
    return Rule(rule_id, pattern, regex)


def parse_policy(data: Any) -> SpamPolicy:
    if not isinstance(data, dict) or data.get("version") != 1:
        raise ValueError("the spam policy must be a mapping with version 1")
    raw_groups = data.get("groups")
    if not isinstance(raw_groups, list) or not raw_groups:
        raise ValueError("the spam policy needs at least one group")
    seen_ids: set[str] = set()
    names: set[str] = set()
    groups: list[Group] = []
    for raw in raw_groups:
        name = raw.get("name") if isinstance(raw, dict) else None
        rules = raw.get("rules") if isinstance(raw, dict) else None
        if not isinstance(name, str) or not name or name in names:
            raise ValueError(f"group name missing or repeated: {name!r}")
        if not isinstance(rules, list) or not rules:
            raise ValueError(f"group {name} has no rules")
        names.add(name)
        groups.append(Group(name, tuple(_rule(r, seen_ids) for r in rules)))
    return SpamPolicy(1, tuple(groups))


@lru_cache(maxsize=8)
def load_policy(path: Path | None = None) -> SpamPolicy:
    """The rules in `path`, or in the real policy file when no path is given."""
    source = path or POLICY_FILE
    return parse_policy(yaml.safe_load(source.read_text(encoding="utf-8")))
