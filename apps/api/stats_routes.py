"""Overview numbers (S1): live, read only, any signed-in role."""

from datetime import UTC, datetime, timedelta
from datetime import date as date_type
from typing import Annotated, Any

from fastapi import APIRouter, Query

from apps.api import schemas as s
from apps.api.deps import EngineDep, IdentityDep
from zyrox import stats
from zyrox.auth.errors import AuthError
from zyrox.common.db import tenant_session

router = APIRouter(prefix="/api/v1", tags=["stats"])
PROBLEM: dict[int | str, dict[str, Any]] = {"4XX": {"model": s.Problem}}
MAX_DAYS_AWAY = 400


@router.get(
    "/stats/overview",
    operation_id="get_stats_overview",
    response_model=s.OverviewStats,
    responses=PROBLEM,
)
def get_stats_overview(
    engine: EngineDep, who: IdentityDep, range: s.Range = "today"
) -> s.OverviewStats:
    with tenant_session(engine, who.tenant_id) as session:
        result = stats.overview(session, range, datetime.now(UTC))
    return s.OverviewStats(
        emails_received=result.emails_received,
        emails_delta_pct=float(result.emails_delta_pct),
        chats_answered=0,
        chat_first_words_ms_avg=0,
        ai_answered_pct=0.0,
        waiting_for_approval=result.waiting_for_approval,
    )


@router.get(
    "/stats/hourly",
    operation_id="get_stats_hourly",
    response_model=s.HourlyStats,
    responses=PROBLEM,
)
def get_stats_hourly(
    engine: EngineDep, who: IdentityDep, date: Annotated[date_type | None, Query()] = None
) -> s.HourlyStats:
    today = datetime.now(stats.IST).date()
    day = date or today
    if abs(day - today) > timedelta(days=MAX_DAYS_AWAY):
        raise AuthError(422, "bad_date", "Pick a date within the last or next 400 days.")
    with tenant_session(engine, who.tenant_id) as session:
        hours = stats.hourly(session, day)
    return s.HourlyStats(hours=[s.HourCount(hour=h.hour, messages=h.messages) for h in hours])


@router.get(
    "/stats/outcomes",
    operation_id="get_stats_outcomes",
    response_model=s.OutcomeStats,
    responses=PROBLEM,
)
def get_stats_outcomes(
    engine: EngineDep, who: IdentityDep, range: s.Range = "today"
) -> s.OutcomeStats:
    with tenant_session(engine, who.tenant_id) as session:
        result = stats.outcomes(session, range, datetime.now(UTC))
    return s.OutcomeStats(
        ai_answered=result.ai_answered,
        sent_to_person=result.sent_to_person,
        blocked=result.blocked,
    )
