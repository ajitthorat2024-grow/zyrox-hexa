"""Sign-in endpoints (docs/03-api-contract.md, Auth)."""

from typing import Any

from fastapi import APIRouter, Depends, Request, Response

from apps.api import schemas as s
from apps.api.deps import (
    CSRF_COOKIE,
    SESSION_COOKIE,
    EngineDep,
    IdentityDep,
    require_csrf,
)
from zyrox.auth import service, tokens
from zyrox.auth.permissions import permissions_for
from zyrox.common.config import get_settings

router = APIRouter(prefix="/api/v1")
PROBLEM: dict[int | str, dict[str, Any]] = {"4XX": {"model": s.Problem}}


def _me(identity: service.Identity) -> s.Me:
    return s.Me(
        user=s.User(
            id=str(identity.user_id),
            name=identity.name,
            email=identity.email,
            role=identity.role,
        ),
        tenant=s.Tenant(id=str(identity.tenant_id), name=identity.tenant_name),
        permissions=permissions_for(identity.role),
    )


def _set_cookies(response: Response, new: service.NewSession) -> None:
    """The session cookie is unreadable by scripts; the CSRF cookie is readable on purpose."""
    token = new.cookie.partition(".")[2]
    complete = not new.mfa_required
    max_age = int(service.REMEMBERED_FOR.total_seconds()) if complete and new.remember else None
    common = {
        "max_age": max_age,
        "path": "/",
        "samesite": "lax",
        "secure": get_settings().environment != "local",
    }
    response.set_cookie(SESSION_COOKIE, new.cookie, httponly=True, **common)  # type: ignore[arg-type]
    csrf = tokens.csrf_token(tokens.hash_token(token))
    response.set_cookie(CSRF_COOKIE, csrf, httponly=False, **common)  # type: ignore[arg-type]


def _clear_cookies(response: Response) -> None:
    response.delete_cookie(SESSION_COOKIE, path="/")
    response.delete_cookie(CSRF_COOKIE, path="/")


@router.post(
    "/auth/login",
    operation_id="post_auth_login",
    response_model=s.LoginResponse,
    tags=["auth"],
    responses=PROBLEM,
)
def login(
    payload: s.LoginRequest, request: Request, response: Response, engine: EngineDep
) -> s.LoginResponse:
    new = service.login(
        engine,
        payload.email,
        payload.password,
        payload.remember,
        request.headers.get("user-agent"),
    )
    _set_cookies(response, new)
    return s.LoginResponse(mfa_required=new.mfa_required)


@router.post(
    "/auth/mfa/verify",
    operation_id="post_auth_mfa_verify",
    response_model=s.Me,
    tags=["auth"],
    responses=PROBLEM,
    dependencies=[Depends(require_csrf)],
)
def verify_mfa(
    payload: s.MfaRequest, request: Request, response: Response, engine: EngineDep
) -> s.Me:
    new = service.verify_mfa(engine, request.cookies.get(SESSION_COOKIE), payload.code)
    _set_cookies(response, new)
    if new.identity is None:
        raise service.NO_SESSION
    return _me(new.identity)


@router.post(
    "/auth/logout",
    operation_id="post_auth_logout",
    status_code=204,
    tags=["auth"],
    responses=PROBLEM,
    dependencies=[Depends(require_csrf)],
)
def logout(request: Request, engine: EngineDep) -> Response:
    service.logout(engine, request.cookies.get(SESSION_COOKIE))
    response = Response(status_code=204)
    _clear_cookies(response)
    return response


@router.post(
    "/auth/password/forgot",
    operation_id="post_auth_password_forgot",
    status_code=202,
    tags=["auth"],
    responses=PROBLEM,
)
def forgot_password(payload: s.ForgotPasswordRequest, engine: EngineDep) -> Response:
    """Always 202, so the answer never says whether an address has an account."""
    service.request_password_reset(engine, payload.email)
    return Response(status_code=202)


@router.get("/me", operation_id="get_me", response_model=s.Me, tags=["me"], responses=PROBLEM)
def me(identity: IdentityDep) -> s.Me:
    return _me(identity)
