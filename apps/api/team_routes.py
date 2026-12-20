"""Settings > Team: the list of people is real (read only). Invite, role change and removal stay
stubs: they need audit rows and rules from the business."""

from typing import Annotated, Any, cast

from fastapi import APIRouter, Depends

from apps.api import schemas as s
from apps.api.deps import EngineDep, require_permission
from zyrox import team
from zyrox.auth import service
from zyrox.auth.errors import AuthError
from zyrox.common.db import tenant_session

router = APIRouter(prefix="/api/v1", tags=["users"])
PROBLEM: dict[int | str, dict[str, Any]] = {"4XX": {"model": s.Problem}}
MAX_PAGE = 100
TeamReader = Annotated[service.Identity, Depends(require_permission("team:read"))]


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
        items=[
            s.User(id=str(r.id), name=r.name, email=r.email, role=cast(s.Role, r.role))
            for r in page
        ],
        next_cursor=team.encode_cursor(page[-1]) if len(rows) > size else None,
    )
