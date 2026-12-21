"""Settings > Team: the list of people, and invite, change role and remove (admin only, ADR-0033).

An invite returns a one-time link for the admin to hand over (no email is sent); only its hash is
stored. Every change is audited in the same transaction (see `zyrox.team`)."""

from typing import Annotated, Any, cast
from uuid import UUID

from fastapi import APIRouter, Depends, Response

from apps.api import schemas as s
from apps.api.deps import EngineDep, require_csrf, require_permission
from zyrox import team
from zyrox.auth import service
from zyrox.auth.errors import AuthError
from zyrox.common.config import get_settings
from zyrox.common.db import tenant_session

router = APIRouter(prefix="/api/v1", tags=["users"])
PROBLEM: dict[int | str, dict[str, Any]] = {"4XX": {"model": s.Problem}}
MAX_PAGE = 100
TeamReader = Annotated[service.Identity, Depends(require_permission("team:read"))]
Manager = Annotated[service.Identity, Depends(require_permission("team:manage"))]


def _user(row: team.UserRow) -> s.User:
    return s.User(id=str(row.id), name=row.name, email=row.email, role=cast(s.Role, row.role))


@router.get(
    "/users",
    operation_id="get_users",
    response_model=s.Page[s.User],
    responses=PROBLEM,
)
def get_users(
    engine: EngineDep,
    who: TeamReader,
    cursor: str | None = None,
    limit: int | None = None,
) -> s.Page[s.User]:
    size = max(1, min(limit if limit is not None else 50, MAX_PAGE))
    after = None
    if cursor:
        after = team.decode_cursor(cursor)
        if after is None:
            raise AuthError(400, "bad_cursor", "That page marker is not valid.")
    with tenant_session(engine, who.tenant_id) as session:
        rows = team.list_users(session, after=after, limit=size + 1)
    page = rows[:size]
    return s.Page[s.User](
        items=[_user(r) for r in page],
        next_cursor=team.encode_cursor(page[-1]) if len(rows) > size else None,
    )


@router.post(
    "/users/invite",
    operation_id="post_users_invite",
    response_model=s.InviteResult,
    status_code=201,
    responses=PROBLEM,
    dependencies=[Depends(require_csrf)],
)
def post_users_invite(
    payload: s.InviteRequest, engine: EngineDep, who: Manager, response: Response
) -> s.InviteResult:
    with tenant_session(engine, who.tenant_id) as session:
        made = team.invite(
            session,
            who.tenant_id,
            who.user_id,
            payload.name.strip(),
            payload.email.strip(),
            payload.role,
            team.new_trace_id(),
        )
    response.headers["Cache-Control"] = "no-store"
    base = get_settings().public_base_url.rstrip("/")
    return s.InviteResult(
        user=_user(made.user),
        invite_link=f"{base}/accept-invite?token={made.token}",
        expires_at=made.expires_at,
    )


@router.patch(
    "/users/{id}",
    operation_id="patch_users_id",
    response_model=s.User,
    responses=PROBLEM,
    dependencies=[Depends(require_csrf)],
)
def patch_users_id(id: UUID, payload: s.UserPatch, engine: EngineDep, who: Manager) -> s.User:
    with tenant_session(engine, who.tenant_id) as session:
        row = team.change_role(
            session, who.tenant_id, who.user_id, id, payload.role, team.new_trace_id()
        )
    return _user(row)


@router.delete(
    "/users/{id}",
    operation_id="delete_users_id",
    status_code=204,
    response_class=Response,
    responses=PROBLEM,
    dependencies=[Depends(require_csrf)],
)
def delete_users_id(id: UUID, engine: EngineDep, who: Manager) -> Response:
    with tenant_session(engine, who.tenant_id) as session:
        team.remove(session, who.tenant_id, who.user_id, id, team.new_trace_id())
    return Response(status_code=204)
