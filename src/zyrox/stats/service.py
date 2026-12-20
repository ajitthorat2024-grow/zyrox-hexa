"""Live counts for the Overview. Day boundaries are IST (Asia/Kolkata, no daylight saving).

No subject, address or body is read: only counts and timestamps.
"""

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.orm import Session

IST = ZoneInfo("Asia/Kolkata")
DAYS = {"today": 1, "7d": 7, "30d": 30}
HOURS_IN_DAY = 24


@dataclass(frozen=True)
class Window:
    """`[start, now)` and the adjacent previous window of equal length `[prev_start, start)`."""

    start: datetime
    prev_start: datetime


@dataclass(frozen=True)
class HourCount:
    hour: int
    messages: int


@dataclass(frozen=True)
class Overview:
    emails_received: int
    emails_delta_pct: Decimal
    waiting_for_approval: int


@dataclass(frozen=True)
class Outcomes:
    ai_answered: int
    sent_to_person: int
    blocked: int


def ist_midnight(moment: datetime) -> datetime:
    local = moment.astimezone(IST).replace(hour=0, minute=0, second=0, microsecond=0)
    return local.astimezone(UTC)


def window(range_: str, now: datetime) -> Window:
    """N IST days ending now, including today; raises ValueError for an unknown range."""
    if range_ not in DAYS:
        raise ValueError(f"unknown range: {range_}")
    days = DAYS[range_]
    start = ist_midnight(now) - timedelta(days=days - 1)
    return Window(start=start, prev_start=start - timedelta(days=days))


def delta_pct(current: int, previous: int) -> Decimal:
    """Change against the previous window, one decimal; 0.0 when there is nothing to compare."""
    if previous == 0:
        return Decimal("0.0")
    change = (Decimal(current) - Decimal(previous)) * 100 / Decimal(previous)
    return change.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)


def fill_hours(counts: dict[int, int]) -> list[HourCount]:
    """Always the 24 IST hours in order, zero where nothing arrived."""
    return [HourCount(hour, counts.get(hour, 0)) for hour in range(HOURS_IN_DAY)]


def overview(session: Session, range_: str, now: datetime) -> Overview:
    w = window(range_, now)
    row = session.execute(
        text(
            "select"
            " count(*) filter (where received_at >= :start),"
            " count(*) filter (where received_at >= :prev and received_at < :start)"
            " from inbound_messages where received_at >= :prev"
        ),
        {"start": w.start, "prev": w.prev_start},
    ).one()
    current, previous = int(row[0]), int(row[1])
    pending = session.execute(
        text("select count(*) from review_items where status = 'pending'")
    ).scalar_one()
    return Overview(current, delta_pct(current, previous), int(pending))


def hourly(session: Session, day: date) -> list[HourCount]:
    start = datetime(day.year, day.month, day.day, tzinfo=IST)
    end = start + timedelta(days=1)
    rows = session.execute(
        text(
            "select extract(hour from received_at at time zone 'Asia/Kolkata')::int, count(*)"
            " from inbound_messages where received_at >= :start and received_at < :end"
            " group by 1"
        ),
        {"start": start, "end": end},
    ).all()
    return fill_hours({int(r[0]): int(r[1]) for r in rows})


def outcomes(session: Session, range_: str, now: datetime) -> Outcomes:
    start = window(range_, now).start
    sent = session.execute(
        text("select count(*) from classifications where needs_person and created_at >= :start"),
        {"start": start},
    ).scalar_one()
    blocked = session.execute(
        text(
            "select count(*) from spam_verdicts where released_at is null and created_at >= :start"
        ),
        {"start": start},
    ).scalar_one()
    return Outcomes(ai_answered=0, sent_to_person=int(sent), blocked=int(blocked))
