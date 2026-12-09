"""Retention: delete old raw mail, its text document and its rows (ADR-0010)."""

from zyrox.retention.service import (
    PurgeResult,
    make_handler,
    purge_tenant,
    schedule_purges,
)

__all__ = ["PurgeResult", "make_handler", "purge_tenant", "schedule_purges"]
