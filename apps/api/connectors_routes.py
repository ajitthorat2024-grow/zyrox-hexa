"""Connectors screen: the catalog of what can be connected (static, any signed-in person)."""

from typing import Any

from fastapi import APIRouter

from apps.api import schemas as s
from apps.api.deps import IdentityDep
from zyrox.connectors.catalog import CATALOG

router = APIRouter(prefix="/api/v1", tags=["connectors"])
PROBLEM: dict[int | str, dict[str, Any]] = {"4XX": {"model": s.Problem}}


@router.get(
    "/connectors/catalog",
    operation_id="get_connectors_catalog",
    response_model=s.Page[s.CatalogEntry],
    responses=PROBLEM,
)
def get_connectors_catalog(_who: IdentityDep) -> s.Page[s.CatalogEntry]:
    """Every connector we list, with what works today. Paging parameters are not needed."""
    return s.Page[s.CatalogEntry](
        items=[
            s.CatalogEntry(
                type=i.type,
                group=i.group,
                name=i.name,
                description=i.description,
                status=i.status,
            )
            for i in CATALOG
        ],
        next_cursor=None,
    )
