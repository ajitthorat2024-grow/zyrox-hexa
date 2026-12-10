"""AI operations: /metrics for Prometheus and the admin-only AI Health page (ADR-0017)."""

from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, HTTPException, Response
from prometheus_client import CollectorRegistry
from sqlalchemy import text

from apps.api import schemas as s
from apps.api.deps import EngineDep, require_permission
from zyrox.auth import service
from zyrox.common.config import get_settings
from zyrox.common.db import tenant_session
from zyrox.observability.metrics import DbCollector, authorized, render

router = APIRouter(tags=["ops"])
PROBLEM: dict[int | str, dict[str, Any]] = {"4XX": {"model": s.Problem}}
Admin = Annotated[service.Identity, Depends(require_permission("ai:read"))]
RECENT = 25


@router.get("/metrics", include_in_schema=False)
def metrics(engine: EngineDep, authorization: Annotated[str | None, Header()] = None) -> Response:
    if not authorized(authorization, get_settings().metrics_token.get_secret_value()):
        raise HTTPException(status_code=404)  # off, or not Prometheus: it does not exist
    registry = CollectorRegistry()
    registry.register(DbCollector(engine))
    body, content_type = render(registry)
    return Response(body, media_type=content_type)


@router.get(
    "/api/v1/ai-ops",
    operation_id="get_ai_ops",
    response_model=s.AiOps,
    responses=PROBLEM,
)
def ai_health(engine: EngineDep, who: Admin) -> s.AiOps:
    """Five headline numbers for this tenant over the last 24 hours, and its recent model calls."""
    since = datetime.now(UTC) - timedelta(hours=24)
    with tenant_session(engine, who.tenant_id) as session:
        done = session.execute(
            text(
                "select count(*) as n, count(*) filter (where not needs_person) as auto"
                " from classifications where created_at >= :s"
            ),
            {"s": since},
        ).one()
        calls = session.execute(
            text(
                "select count(*) as n, count(*) filter (where result <> 'ok') as bad,"
                " percentile_cont(0.95) within group (order by latency_ms)"
                "   filter (where result = 'ok') as p95 from llm_calls where created_at >= :s"
            ),
            {"s": since},
        ).one()
        evaluation = session.execute(
            text("select accuracy, labelled from eval_runs order by created_at desc limit 1")
        ).one_or_none()
        recent = session.execute(
            text(
                "select created_at, prompt_id, prompt_version, model, mailbox_type, latency_ms,"
                " tokens_in, tokens_out, agreement, result, retries from llm_calls"
                " order by created_at desc, id desc limit :n"
            ),
            {"n": RECENT},
        ).all()
    return s.AiOps(
        classified_24h=int(done.n),
        auto_share=None if done.n == 0 else round(int(done.auto) / int(done.n), 3),
        latency_p95_ms=None if calls.p95 is None else int(calls.p95),
        error_rate=None if calls.n == 0 else round(int(calls.bad) / int(calls.n), 3),
        eval_accuracy=None if evaluation is None else round(float(evaluation.accuracy), 3),
        eval_labelled=0 if evaluation is None else int(evaluation.labelled),
        recent_calls=[
            s.LlmCall(
                at=r.created_at,
                prompt=r.prompt_id,
                prompt_version=r.prompt_version,
                model=r.model,
                mailbox_type="personal" if r.mailbox_type == "personal" else "company",
                latency_ms=r.latency_ms,
                tokens_in=r.tokens_in,
                tokens_out=r.tokens_out,
                agreement=r.agreement,
                result=r.result,
                retries=r.retries,
            )
            for r in recent
        ],
    )
