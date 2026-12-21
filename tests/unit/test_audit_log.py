"""PR 6 helpers of `zyrox.audit_log.service` (plan-pr6-audit.md): pure logic, no database."""

import base64
from datetime import UTC, date, datetime

import pytest

from zyrox.audit_log import service


@pytest.mark.parametrize("prefix", ["=", "+", "-", "@", "\t", "\r"])
def test_escape_cell_prefixes_an_apostrophe_on_every_formula_starter(prefix: str) -> None:
    assert service.escape_cell(f"{prefix}1+1") == f"'{prefix}1+1"


@pytest.mark.parametrize("value", ["", "plain", "a=b", "x-y", "cust-17", "'quoted", " =space"])
def test_escape_cell_leaves_safe_text_alone(value: str) -> None:
    assert service.escape_cell(value) == value


def test_ist_range_is_the_ist_day_in_utc_with_an_exclusive_end() -> None:
    start, end = service.ist_range(date(2026, 3, 10), date(2026, 3, 10))
    assert start == datetime(2026, 3, 9, 18, 30, tzinfo=UTC)
    assert end == datetime(2026, 3, 10, 18, 30, tzinfo=UTC)


def test_ist_range_spans_several_days_and_crosses_a_month_end() -> None:
    start, end = service.ist_range(date(2026, 2, 27), date(2026, 3, 1))
    assert start == datetime(2026, 2, 26, 18, 30, tzinfo=UTC)
    assert end == datetime(2026, 3, 1, 18, 30, tzinfo=UTC)


def test_ist_range_with_dates_missing_leaves_that_side_open() -> None:
    _, end = service.ist_range(date(2026, 3, 10), None)
    assert end is None


def test_a_cursor_round_trips_through_decode() -> None:
    at = datetime(2026, 3, 10, 9, 30, 15, 123456, tzinfo=UTC)
    raw = f"{at.isoformat()}|42".encode()
    assert service.decode_cursor(base64.urlsafe_b64encode(raw).decode()) == (at, 42)


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "nonsense",
        "|1",
        "2026-03-10T09:00:00+00:00|",
        "2026-03-10T09:00:00+00:00|x",
        "2026-03-10T09:00:00+00:00|1\x00",
        "not-a-date|1",
    ],
)
def test_a_cursor_that_is_not_ours_decodes_to_none(raw: str) -> None:
    assert service.decode_cursor(base64.urlsafe_b64encode(raw.encode()).decode()) is None


@pytest.mark.parametrize("cursor", ["!!!", "a", "====", "\x00"])
def test_garbage_that_is_not_base64_decodes_to_none(cursor: str) -> None:
    assert service.decode_cursor(cursor) is None
