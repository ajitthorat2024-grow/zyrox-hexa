"""Tenant settings: the kill switch, data retention and the hourly send cap."""

from zyrox.settings.service import (
    DEFAULT_CAP,
    DEFAULT_RETENTION_DAYS,
    DataValues,
    read_data,
    read_paused,
    set_data,
    set_paused,
)

__all__ = [
    "DEFAULT_CAP",
    "DEFAULT_RETENTION_DAYS",
    "DataValues",
    "read_data",
    "read_paused",
    "set_data",
    "set_paused",
]
