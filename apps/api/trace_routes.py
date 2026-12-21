"""One trace of a decision (admin, supervisor, agent). Read-only: it writes no audit row.

Ids and codes only, never mail text or a person's name. See `zyrox.audit_log.trace`.
"""

from typing import Annotated, Any, Literal, cast
from uuid import uuid4

from fastapi import APIRouter, Depends, Path, Response

from apps.api import schemas as s
from apps.api.deps import EngineDep, require_permission
from zyrox.audit_log import trace
from zyrox.auth import service as auth
from zyrox.auth.errors import AuthError
from zyrox.common.config import get_settings
from zyrox.common.db import tenant_session

router = APIRouter(prefix="/api/v1", tags=["audit"])
PROBLEM: dict[int | str, dict[str, Any]] = {"4XX": {"model": s.Problem}}
Status = Literal["info", "ok", "ai", "blocked", "sent"]
Reader = Annotated[auth.Identity, Depends(require_permission("traces:read"))]


@router.get(
    "/traces/{trace_id}",
    operation_id="get_traces_trace_id",
    response_model=s.Trace,
    responses=PROBLEM,
)
def get_traces_trace_id(
    engine: EngineDep,
    who: Reader,
    response: Response,
    trace_id: Annotated[str, Path(max_length=100)],
) -> s.Trace:
    with tenant_session(engine, who.tenant_id) as session:
        data = trace.get_trace(session, trace_id)
    if data is None:
        raise AuthError(404, "not_found", "That trace was not found.")
    response.headers["X-Trace-Id"] = uuid4().hex
    return s.Trace(
        trace_id=data.trace_id,
        customer=data.customer,
        topic=data.topic,
        started_at=data.started_at,
        total_ms=data.total_ms,
        steps=[
            s.TraceStep(
                name=x.name,
                detail=x.detail,
                offset_ms=x.offset_ms,
                status=cast(Status, x.status),
                gate=x.gate,
            )
            for x in data.steps
        ],
        model_version=data.model_version,
        policy_version=data.policy_version,
        manifest_id=data.manifest_id,
        kms_key_alias=get_settings().kms_key_alias,
    )
