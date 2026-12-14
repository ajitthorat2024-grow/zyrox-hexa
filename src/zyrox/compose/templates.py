"""Approved reply templates (ADR-0026): load, lint, fill.

A template is a versioned file in `prompts/replies/`. Every fact in the wording is a `{{slot}}`;
the literal text holds no number, date, amount or name. A file without an approver or an approval
date is not loaded, so the case goes to a person. Lint messages never echo the template text.
"""

import re
from datetime import date
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict

SLOT = re.compile(r"\{\{([a-z_]+)\}\}")
REPLIES_DIR = Path(__file__).resolve().parents[3] / "prompts" / "replies"
GREETING = "Hello {{customer_name}},"
KNOWN_SLOTS = {"customer_name", "refund_id", "refund_amount", "order_id", "order_status"}
CURRENCY_SIGNS = "₹$€£"
CAPITAL_PAIR = re.compile(r"\b[A-Z][a-z]*\s+[A-Z][a-z]*\b")
STATUS_WORD = re.compile(r"[a-z]+")


class TemplateNotApproved(Exception):
    """The file has no approver or no approval date."""


class Template(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str
    version: int
    intent: str
    approved_by: str
    approved_on: date
    slots: list[str]
    body: str
    status_words: dict[str, str] = {}


def _blank(value: object) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def load_template(template_id: str, directory: Path = REPLIES_DIR) -> Template:
    raw: Any = yaml.safe_load((directory / f"{template_id}.yaml").read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("the template file is not a mapping")
    if _blank(raw.get("approved_by")) or _blank(raw.get("approved_on")):
        raise TemplateNotApproved("the template has no approver or approval date")
    template = Template.model_validate(raw)
    if template.id != template_id:
        raise ValueError("the template id must equal the file name")
    return template


def lint_template(t: Template) -> list[str]:
    problems: list[str] = []
    used = set(SLOT.findall(t.body))
    if used != set(t.slots) or len(t.slots) != len(set(t.slots)):
        problems.append("the slots used in the wording differ from the declared slots")
    if not set(t.slots) <= KNOWN_SLOTS:
        problems.append("a slot name is not on the approved list")
    if not t.body.startswith(GREETING + "\n"):
        problems.append("the wording must start with the approved greeting")
    literal = SLOT.sub("", t.body)
    if any(ch.isdigit() for ch in literal):
        problems.append("the literal wording contains a digit")
    if any(sign in literal for sign in CURRENCY_SIGNS):
        problems.append("the literal wording contains a currency sign")
    if any(CAPITAL_PAIR.search(line) for line in literal.splitlines()):
        problems.append("two capitalised words in a row could read as a name")
    if any(not STATUS_WORD.fullmatch(word) for word in t.status_words.values()):
        problems.append("a status word must be a single lowercase word")
    return problems


def render(t: Template, values: dict[str, str]) -> str:
    if set(values) != set(t.slots):
        raise ValueError("the values do not match the template slots")
    if "order_status" in values and values["order_status"] not in t.status_words.values():
        raise ValueError("the order status is not an approved word")
    return SLOT.sub(lambda m: values[m.group(1)], t.body)


def skeleton(t: Template) -> str:
    """The wording to store: tokens kept, no customer value."""
    return t.body
