"""Reading the team list. Only id, name, email and role: never a password hash, MFA or Google id.
Disabled people are hidden; active and invited ones are shown. Paging is keyset on
`(lower(name), id)`; the cursor is that pair, url-safe base64 encoded."""

import base64
import binascii
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

_LIST = text(
    "select id, name, email, role, lower(name) as sort_key from users"
    " where status <> 'disabled'"
    " and (cast(:k as text) is null or (lower(name), id) > (cast(:k as text), cast(:i as uuid)))"
    " order by lower(name), id limit :n"
)


@dataclass(frozen=True)
class UserRow:
    id: UUID
    name: str
    email: str
    role: str
    sort_key: str


def encode_cursor(row: UserRow) -> str:
    raw = f"{row.id}|{row.sort_key}".encode()
    return base64.urlsafe_b64encode(raw).decode()


def decode_cursor(cursor: str) -> tuple[str, UUID] | None:
    """The `(sort key, id)` a cursor stands for, or None if it is not one of ours."""
    # The key is lower(name), the same expression and collation as the SQL order by.
    try:
        raw = base64.b64decode(cursor.encode(), altchars=b"-_", validate=True).decode()
        ident, _, key = raw.partition("|")
        if "\x00" in key:  # Postgres text cannot hold NUL
            return None
        return key, UUID(ident)
    except (ValueError, binascii.Error):
        return None


def list_users(session: Session, *, after: tuple[str, UUID] | None, limit: int) -> list[UserRow]:
    """Up to `limit` people after the cursor, in name order (RLS keeps it to one tenant)."""
    key, ident = after if after else (None, None)
    rows = session.execute(_LIST, {"k": key, "i": ident, "n": limit}).all()
    return [UserRow(r.id, r.name, r.email, r.role, r.sort_key) for r in rows]
