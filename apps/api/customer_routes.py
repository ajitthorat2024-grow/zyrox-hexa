"""Customer sources (S9): the list, and the check that a source is safe to use (ADR-0023).

The list never opens the client's system and never returns a secret or the column mapping. The test
opens the system read-only, proves the role cannot write, and only then turns the source on.
"""

import logging
from collections.abc import Callable
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends
from sqlalchemy import text

from apps.api import schemas as s
from apps.api.deps import (
    EngineDep,
    IdentityDep,
    get_customer_opener,
    require_csrf,
    require_permission,
)
from zyrox.auth import service
from zyrox.auth.errors import AuthError
from zyrox.common.db import tenant_session
from zyrox.customer.connector import CustomerConnector, ReadOnlyViolation, SourceConfig

router = APIRouter(prefix="/api/v1", tags=["connectors"])
PROBLEM: dict[int | str, dict[str, Any]] = {"4XX": {"model": s.Problem}}
Manager = Annotated[service.Identity, Depends(require_permission("connectors:manage"))]
Opener = Annotated[Callable[[SourceConfig], CustomerConnector], Depends(get_customer_opener)]
Shown = Literal["connected", "failing", "pending"]
Check = Literal["connect", "read_only", "sample_lookup"]
CHECKS: tuple[Check, ...] = ("connect", "read_only", "sample_lookup")
SHOWN: dict[str, Shown] = {"active": "connected", "failed": "failing"}
DETAIL: dict[Shown, str] = {
    "connected": "Connected, read only",
    "failing": "The last check failed",
    "pending": "Not checked yet",
}

log = logging.getLogger("zyrox.customer")


@router.get(
    "/customer-sources",
    operation_id="get_customer_sources",
    response_model=s.Page[s.CustomerSource],
    responses=PROBLEM,
)
def get_customer_sources(engine: EngineDep, who: IdentityDep) -> s.Page[s.CustomerSource]:
    with tenant_session(engine, who.tenant_id) as session:
        rows = session.execute(
            text(
                "select id, type, display_name, status, customer_count, last_sync_at"
                " from customer_sources order by created_at, id"
            )
        ).all()
    items = []
    for r in rows:
        shown = SHOWN.get(r.status, "pending")
        items.append(
            s.CustomerSource(
                id=str(r.id),
                type=r.type,
                display=r.display_name,
                status=shown,
                detail=DETAIL[shown],
                customer_count=r.customer_count,
                last_sync_at=r.last_sync_at,
            )
        )
    return s.Page[s.CustomerSource](items=items, next_cursor=None)


def _run_checks(connector: CustomerConnector) -> tuple[dict[Check, bool], int | None]:
    """connect, read_only, sample_lookup, in that order; a check that cannot run has failed."""
    result = dict.fromkeys(CHECKS, False)
    try:
        connector.prove_read_only()  # the first thing that really talks to the system
        result["connect"] = result["read_only"] = True
    except ReadOnlyViolation:
        result["connect"] = True
    except Exception as error:
        log.warning("customer_source_connect_failed error=%s", type(error).__name__)
    if not result["read_only"]:
        return result, None
    try:
        count = connector.customer_count()
    except Exception as error:
        log.warning("customer_source_sample_failed error=%s", type(error).__name__)
        return result, None
    result["sample_lookup"] = True
    return result, count


@router.post(
    "/customer-sources/{id}/test",
    operation_id="post_customer_sources_id_test",
    response_model=s.SourceTestResult,
    responses=PROBLEM,
    dependencies=[Depends(require_csrf)],
)
def post_customer_source_test(
    id: str, engine: EngineDep, who: Manager, opener: Opener
) -> s.SourceTestResult:
    try:
        source_id = UUID(id)
    except ValueError:
        raise AuthError(404, "not_found", "No such customer system.") from None
    with tenant_session(engine, who.tenant_id) as session:
        row = session.execute(
            text("select type, secret_ref, mapping from customer_sources where id = :i"),
            {"i": source_id},
        ).one_or_none()
    if row is None:
        raise AuthError(404, "not_found", "No such customer system.")
    config = SourceConfig(type=row.type, secret_ref=row.secret_ref, mapping=row.mapping)
    checks: dict[Check, bool] = dict.fromkeys(CHECKS, False)
    count: int | None = None
    connector: CustomerConnector | None = None
    try:
        connector = opener(config)
        checks, count = _run_checks(connector)
    except Exception as error:  # secret missing, bad mapping, unreachable: an answer, not a 500
        log.warning("customer_source_open_failed error=%s", type(error).__name__)
    finally:
        if connector is not None:
            connector.close()
    ok = all(checks.values())
    with tenant_session(engine, who.tenant_id) as session:
        session.execute(
            text(
                "update customer_sources set status = :st, updated_at = now(),"
                " customer_count = case when :ok then cast(:n as bigint) else customer_count end,"
                " last_sync_at = case when :ok then now() else last_sync_at end,"
                " readonly_verified_at = case when :ok then now()"
                " when :unsafe then null else readonly_verified_at end where id = :i"
            ),
            {
                "st": "active" if ok else "failed",
                "ok": ok,
                "n": count,
                "unsafe": checks["connect"] and not checks["read_only"],
                "i": source_id,
            },
        )
        service.audit(
            session,
            who.tenant_id,
            "customer_source.tested",
            "ok" if ok else "failed",
            who.user_id,
            {"source_id": str(source_id), "checks": checks},
        )
    return s.SourceTestResult(
        ok=ok,
        checks=[s.SourceCheck(name=name, passed=checks[name]) for name in CHECKS],
        customer_count=count,
        status="active" if ok else "failed",
    )
