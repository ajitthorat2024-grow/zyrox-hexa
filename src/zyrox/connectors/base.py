"""The one plug every mail source is turned into (Developer Guide 9.1).

Gmail, IMAP, SES and the REST API all end as a `RawMessage` handed to ingestion, so nothing after
that cares where the mail came from. The guide's sketch is async; the worker here is synchronous,
so these methods are too. `apply_effect` (sending, labelling) arrives with the outbox in M5.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import ClassVar, Protocol
from uuid import UUID


@dataclass(frozen=True)
class ChannelAccountRef:
    """What ingestion needs to know about the mailbox a message came through."""

    id: UUID
    tenant_id: UUID
    type: str
    status: str


@dataclass(frozen=True)
class RawMessage:
    """One email as the source delivered it. `external_id` is stable for that source, so the same
    message arriving twice has the same id (a Gmail message id, an IMAP UID, an Idempotency-Key)."""

    external_id: str
    data: bytes
    received_at: datetime


class Connector(Protocol):
    type: ClassVar[str]
    capabilities: ClassVar[frozenset[str]]

    def sync(self, account: ChannelAccountRef) -> list[RawMessage]:
        """Fetch new mail since the bookmark. Push-only sources return an empty list."""
        ...

    def renew(self, account: ChannelAccountRef) -> None:
        """Keep the connection alive (for example a Gmail watch). Most sources do nothing."""
        ...


REGISTRY: dict[str, type[Connector]] = {}
