"""Settings: the kill switch and the data settings (retention, hourly send cap).

Anyone signed in can read them; only an admin (`settings:manage`) can change them. A change is
audited in the same transaction (see `zyrox.settings`). Region and key alias are read-only and
come from the deployment's configuration.
"""

from typing import Annotated, Any

from fastapi import APIRouter, Depends

from apps.api import schemas as s
from apps.api.deps import EngineDep, IdentityDep, require_csrf, require_permission
from zyrox import settings as tenant_settings
from zyrox.auth import service
from zyrox.common.config import get_settings
from zyrox.common.db import tenant_session

router = APIRouter(prefix="/api/v1", tags=["settings"])
PROBLEM: dict[int | str, dict[str, Any]] = {"4XX": {"model": s.Problem}}
Manager = Annotated[service.Identity, Depends(require_permission("settings:manage"))]


@router.get(
    "/settings/kill-switch",
    operation_id="get_settings_kill_switch",
    response_model=s.KillSwitch,
    responses=PROBLEM,
)
def get_kill_switch(engine: EngineDep, who: IdentityDep) -> s.KillSwitch:
    with tenant_session(engine, who.tenant_id) as session:
        return s.KillSwitch(paused=tenant_settings.read_paused(session, who.tenant_id))


@router.put(
    "/settings/kill-switch",
    operation_id="put_settings_kill_switch",
    response_model=s.KillSwitch,
    responses=PROBLEM,
    dependencies=[Depends(require_csrf)],
)
def put_kill_switch(payload: s.KillSwitch, engine: EngineDep, who: Manager) -> s.KillSwitch:
    with tenant_session(engine, who.tenant_id) as session:
        tenant_settings.set_paused(session, who.tenant_id, who.user_id, payload.paused)
    return s.KillSwitch(paused=payload.paused)


def _data(values: tenant_settings.DataValues) -> s.DataSettings:
    config = get_settings()
    return s.DataSettings(
        retention_days=values.retention_days,
        max_auto_replies_per_hour=values.max_auto_replies_per_hour,
        region=config.data_region,
        kms_key_alias=config.kms_key_alias,
    )


@router.get(
    "/settings/data",
    operation_id="get_settings_data",
    response_model=s.DataSettings,
    responses=PROBLEM,
)
def get_data(engine: EngineDep, who: IdentityDep) -> s.DataSettings:
    with tenant_session(engine, who.tenant_id) as session:
        return _data(tenant_settings.read_data(session, who.tenant_id))


@router.put(
    "/settings/data",
    operation_id="put_settings_data",
    response_model=s.DataSettings,
    responses=PROBLEM,
    dependencies=[Depends(require_csrf)],
)
def put_data(payload: s.DataSettingsPatch, engine: EngineDep, who: Manager) -> s.DataSettings:
    new = tenant_settings.DataValues(payload.retention_days, payload.max_auto_replies_per_hour)
    with tenant_session(engine, who.tenant_id) as session:
        tenant_settings.set_data(session, who.tenant_id, who.user_id, new)
    return _data(new)
