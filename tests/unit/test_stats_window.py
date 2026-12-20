"""PR D2 (.claude/reports/real-stubs-cheap-plan.md): pure maths behind /stats/*.

Interface assumed from the plan (the coder must match, or tell QA):
- `zyrox.stats.service.window(range_, now)` -> an object with `.start` and `.prev_start`
  (timezone-aware datetimes; a tuple `(start, prev_start)` is also accepted here).
- `zyrox.stats.service.delta_pct(current, previous)` -> Decimal, one decimal place, 0.0 when
  previous is 0.
- `zyrox.stats.service.fill_hours(counts)` -> 24 entries, hour 0..23, zero filled; entries have
  `hour` and `messages` (attribute or key).
Day boundaries are IST (Asia/Kolkata, UTC+05:30, no daylight saving). Invented values only.
"""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest

from zyrox.stats import service

# 18:45 UTC on 1 Jan 2027 is 00:15 IST on 2 Jan 2027.
NOW = datetime(2027, 1, 1, 18, 45, tzinfo=UTC)
IST_MIDNIGHT = datetime(2027, 1, 1, 18, 30, tzinfo=UTC)


def _pair(w: Any) -> tuple[datetime, datetime]:
    if isinstance(w, tuple):
        return w[0], w[1]
    return w.start, w.prev_start


def test_today_starts_at_ist_midnight_not_utc_midnight() -> None:
    start, prev = _pair(service.window("today", NOW))
    assert start == IST_MIDNIGHT
    assert prev == IST_MIDNIGHT - timedelta(days=1)


def test_a_utc_evening_before_ist_midnight_is_still_the_same_ist_day() -> None:
    now = datetime(2027, 1, 1, 18, 29, tzinfo=UTC)  # 23:59 IST on 1 Jan
    start, _ = _pair(service.window("today", now))
    assert start == datetime(2026, 12, 31, 18, 30, tzinfo=UTC)


def test_seven_days_is_seven_ist_days_including_today() -> None:
    start, prev = _pair(service.window("7d", NOW))
    assert start == IST_MIDNIGHT - timedelta(days=6)
    assert prev == start - timedelta(days=7)


def test_thirty_days_is_thirty_ist_days_including_today() -> None:
    start, prev = _pair(service.window("30d", NOW))
    assert start == IST_MIDNIGHT - timedelta(days=29)
    assert prev == start - timedelta(days=30)


def test_the_previous_window_is_adjacent_and_as_long() -> None:
    for name, days in (("today", 1), ("7d", 7), ("30d", 30)):
        start, prev = _pair(service.window(name, NOW))
        assert start - prev == timedelta(days=days), name


def test_an_unknown_range_is_refused() -> None:
    with pytest.raises((ValueError, KeyError)):
        service.window("90d", NOW)


def test_delta_is_zero_when_the_previous_window_is_empty() -> None:
    result = service.delta_pct(12, 0)
    assert result == Decimal("0.0")
    assert not isinstance(result, float) or result == 0.0


def test_delta_is_zero_when_both_windows_are_empty() -> None:
    assert service.delta_pct(0, 0) == Decimal("0.0")


def test_ten_against_eight_is_up_25_percent() -> None:
    assert service.delta_pct(10, 8) == Decimal("25.0")


def test_a_fall_is_negative() -> None:
    assert service.delta_pct(1, 2) == Decimal("-50.0")


def test_delta_is_rounded_to_one_decimal_with_decimal_maths() -> None:
    assert Decimal(str(service.delta_pct(1, 3))) == Decimal("-66.7")
    assert Decimal(str(service.delta_pct(7, 3))) == Decimal("133.3")
    # a float computation gives 0.30000000000000004 style noise; Decimal does not
    assert Decimal(str(service.delta_pct(103, 100))) == Decimal("3.0")


def _row(entry: Any) -> tuple[int, int]:
    if isinstance(entry, dict):
        return entry["hour"], entry["messages"]
    return entry.hour, entry.messages


def test_the_hourly_shape_is_always_24_hours_zero_filled() -> None:
    rows = [_row(e) for e in service.fill_hours({})]
    assert rows == [(h, 0) for h in range(24)]


def test_the_hourly_shape_keeps_counts_in_the_right_hour() -> None:
    rows = dict(_row(e) for e in service.fill_hours({0: 3, 23: 5, 12: 1}))
    assert len(rows) == 24
    assert (rows[0], rows[12], rows[23]) == (3, 1, 5)
    assert sum(rows.values()) == 9


def test_the_hourly_shape_is_in_hour_order() -> None:
    hours = [_row(e)[0] for e in service.fill_hours({5: 1, 2: 1})]
    assert hours == list(range(24))
