"""Find and keep secrets by reference (CLAUDE.md rule 6).

The database holds only a path such as `env:IMAP_PASSWORD_ACME` or `file:gmail-ab12`, never the
secret. `env:` reads the process environment. `file:` is a local-development stand-in for a secrets
manager (files under SECRETS_DIR, which git ignores) and is refused outside `ENVIRONMENT=local`; a
cloud store gets its own prefix when we deploy. A reference that cannot be resolved raises without
saying anything about the value.
"""

import contextlib
import os
import re
from pathlib import Path

from zyrox.common.config import get_settings

_NAME = re.compile(r"^[A-Za-z0-9._-]{1,120}$")


class SecretUnavailable(Exception):
    """The reference is unknown or nothing is stored under it."""


def _path(name: str) -> Path:
    if not _NAME.match(name) or name.startswith("."):
        raise SecretUnavailable("secret not available")
    return Path(get_settings().secrets_dir) / name


def resolve(reference: str | None) -> str:
    if not reference:
        raise SecretUnavailable("no secret reference")
    scheme, _, name = reference.partition(":")
    if scheme == "env" and name:
        value = os.environ.get(name)
        if value:
            return value
    if scheme == "file" and name and get_settings().environment == "local":
        try:
            value = _path(name).read_text(encoding="utf-8").strip()
        except OSError:
            value = ""
        if value:
            return value
    raise SecretUnavailable("secret not available")


def store_secret(name: str, value: str) -> str:
    """Keep `value` under `name` and return the reference to put in the database."""
    if get_settings().environment != "local":
        raise SecretUnavailable("no secret store is configured for this environment")
    target = _path(name)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(value, encoding="utf-8")
    with contextlib.suppress(OSError):  # Windows ignores POSIX modes; the folder is git-ignored
        target.chmod(0o600)
    return f"file:{name}"
