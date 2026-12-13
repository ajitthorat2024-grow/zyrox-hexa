"""Prompt files: `prompts/<id>.yaml`, versioned, reviewed in pull requests (Developer Guide 11).

A prompt has a fixed `system` text and a `user` template. Templates use `{{name}}` placeholders.
Rendering is one pass over the template, so a value that itself contains `{{x}}` is never expanded.
Untrusted text (an email) goes through `fence` first: it is wrapped in a tag the model is told is
data, and the closing tag cannot be forged from inside it (guardrail G3).
"""

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

PROMPTS_DIR = Path(__file__).resolve().parents[3] / "prompts"
_PLACEHOLDER = re.compile(r"\{\{\s*([a-z_][a-z0-9_]*)\s*\}\}")
_ID = re.compile(r"^[a-z][a-z0-9_]*$")


class PromptError(Exception):
    """A prompt file is missing, malformed, or rendered without all its values."""


@dataclass(frozen=True)
class Prompt:
    id: str
    version: int
    system: str
    user: str
    untrusted: tuple[str, ...] = ()  # placeholders that carry mail text: the client redacts them

    def render_system(self, data: dict[str, Any]) -> str:
        return _fill(self.system, data)

    def render_user(self, data: dict[str, Any]) -> str:
        return _fill(self.user, data)


def _fill(template: str, data: dict[str, Any]) -> str:
    def value(match: re.Match[str]) -> str:
        name = match.group(1)
        if name not in data:
            raise PromptError(f"missing value for placeholder '{name}'")
        return str(data[name])

    return _PLACEHOLDER.sub(value, template)


def fence(text: str, tag: str = "email") -> str:
    """Wrap untrusted text in <tag>...</tag>. Any tag-like text inside cannot close the fence."""
    pattern = re.compile(rf"<(\s*/?\s*{re.escape(tag)}\b)", re.IGNORECASE)
    inner = pattern.sub(lambda m: "<\u200b" + m.group(1), text)  # a zero-width space breaks the tag
    return f"<{tag}>\n{inner}\n</{tag}>"


def load(prompt_id: str, directory: Path | None = None) -> Prompt:
    if not _ID.match(prompt_id):
        raise PromptError("prompt ids are lower-case letters, digits and underscores")
    path = (directory or PROMPTS_DIR) / f"{prompt_id}.yaml"
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except OSError as error:
        raise PromptError(f"prompt '{prompt_id}' not found") from error
    except yaml.YAMLError as error:
        raise PromptError(f"prompt '{prompt_id}' is not valid YAML") from error
    if (
        not isinstance(raw, dict)
        or raw.get("id") != prompt_id
        or not isinstance(raw.get("version"), int)
        or not isinstance(raw.get("system"), str)
        or not isinstance(raw.get("user"), str)
    ):
        raise PromptError(f"prompt '{prompt_id}' needs id, integer version, system and user")
    untrusted = _untrusted(prompt_id, raw)
    return Prompt(prompt_id, raw["version"], raw["system"], raw["user"], untrusted)


def _untrusted(prompt_id: str, raw: dict[str, Any]) -> tuple[str, ...]:
    """The optional `untrusted` list. Fails closed: a typo must not leave a real field open."""
    listed = raw.get("untrusted", [])
    if not isinstance(listed, list) or not all(isinstance(n, str) for n in listed):
        raise PromptError(f"prompt '{prompt_id}': untrusted must be a list of placeholder names")
    known = set(_PLACEHOLDER.findall(raw["system"] + "\n" + raw["user"]))
    unknown = [n for n in listed if n not in known]
    if unknown:
        raise PromptError(f"prompt '{prompt_id}': untrusted names no placeholder: {unknown}")
    return tuple(listed)
