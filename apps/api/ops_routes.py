"""AI operations: /metrics for Prometheus and the admin-only AI Health page (ADR-0017)."""

from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response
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


def _eval_run(r: Any) -> s.EvalRun:
    topics = [
        s.EvalTopic(topic=name, correct=int(v["correct"]), total=int(v["total"]))
        for name, v in sorted(r.per_topic.items())
    ]
    methods = [
        s.EvalMethod(method=name, correct=int(v["correct"]), total=int(v["total"]))
        for name, v in sorted(r.by_method.items())
    ]
    return s.EvalRun(
        id=r.id,
        at=r.created_at,
        model=r.model,
        prompt_version=r.prompt_version,
        labelled=r.labelled,
        correct=sum(t.correct for t in topics),
        accuracy=round(float(r.accuracy), 3),
        human=s.EvalScore(correct=r.human_correct, total=r.human_total),
        synthetic=s.EvalScore(correct=r.synthetic_correct, total=r.synthetic_total),
        held_out=s.EvalScore(correct=r.held_out_correct, total=r.held_out_total),
        flagged_for_person=r.flagged,
        avg_seconds=None if r.avg_seconds is None else float(r.avg_seconds),
        by_method=methods,
        per_topic=topics,
        top_mistakes=[
            s.EvalMistake(label=m["label"], predicted=m["predicted"], count=int(m["count"]))
            for m in r.confusion
        ],
        backfilled=r.source == "backfill",
    )


@router.get(
    "/api/v1/ai-health/evals",
    operation_id="list_eval_runs",
    response_model=s.EvalRuns,
    responses=PROBLEM,
)
def list_eval_runs(
    engine: EngineDep, who: Admin, limit: Annotated[int, Query(ge=1, le=100)] = 20
) -> s.EvalRuns:
    """Saved accuracy checks, newest first: counts only, no mail text."""
    with tenant_session(engine, who.tenant_id) as session:
        rows = session.execute(
            text(
                "select id, created_at, model, prompt_version, labelled, accuracy, human_correct,"
                " human_total, synthetic_correct, synthetic_total, held_out_correct,"
                " held_out_total, flagged, avg_seconds, by_method, per_topic, confusion, source"
                " from eval_runs order by created_at desc, id desc limit :n"
            ),
            {"n": limit},
        ).all()
    return s.EvalRuns(runs=[_eval_run(r) for r in rows])


@router.get(
    "/api/v1/aiops/health",
    operation_id="get_aiops_health",
    response_model=s.AiHealth,
    responses=PROBLEM,
)
def get_aiops_health(engine: EngineDep, who: Admin) -> s.AiHealth:
    """Overview health numbers. null means not measured (no source yet); never a made-up 0."""
    since = datetime.now(UTC) - timedelta(hours=24)
    with tenant_session(engine, who.tenant_id) as session:
        accuracy = session.execute(
            text("select accuracy from eval_runs order by created_at desc, id desc limit 1")
        ).scalar_one_or_none()
        model = session.execute(
            text(
                "select model from llm_calls where created_at >= :s"
                " order by created_at desc, id desc limit 1"
            ),
            {"s": since},
        ).scalar_one_or_none()
    return s.AiHealth(
        gold_accuracy_pct=None if accuracy is None else round(float(accuracy) * 100, 1),
        avg_email_reply_s=None,
        guardrail_blocks_today=None,
        model_version=None if model is None else str(model),
        drift=None,
        gpu_cost_today=None,
        gpu_budget_today=None,
    )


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
        hidden = session.execute(
            text(
                "select coalesce(sum(pii_redacted), 0) as total from llm_calls"
                " where created_at >= :s"
            ),
            {"s": since},
        ).scalar_one()
        by_class = session.execute(
            text(
                "select k.key as cls, sum((k.value)::int) as n from llm_calls c,"
                " jsonb_each_text(c.pii_by_class) as k(key, value)"
                " where c.created_at >= :s group by k.key"
            ),
            {"s": since},
        ).all()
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
        pii_redacted_24h=int(hidden),
        pii_by_class_24h={str(r.cls): int(r.n) for r in by_class if int(r.n) > 0},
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
