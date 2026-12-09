"""Find a secret from the reference stored in the database (CLAUDE.md rule 6).

The database holds only a path such as `env:IMAP_PASSWORD_ACME`, never the secret. `env:` reads the
process environment and is for local development; a cloud secret store gets its own prefix when we
deploy. A reference that cannot be resolved raises without saying anything about the value.
"""

import os


class SecretUnavailable(Exception):
    """The reference is unknown or nothing is stored under it."""


def resolve(reference: str | None) -> str:
    if not reference:
        raise SecretUnavailable("no secret reference")
    scheme, _, name = reference.partition(":")
    if scheme == "env" and name:
        value = os.environ.get(name)
        if value:
            return value
    raise SecretUnavailable("secret not available")
