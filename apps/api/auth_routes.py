"""Sign-in endpoints (docs/03-api-contract.md, Auth)."""

from typing import Any

import segno
from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import RedirectResponse

from apps.api import schemas as s
from apps.api.deps import (
    CSRF_COOKIE,
    SESSION_COOKIE,
    EngineDep,
    GoogleDep,
    IdentityDep,
    require_csrf,
)
from zyrox.auth import google, service, tokens
from zyrox.auth.errors import AuthError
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
    return s.LoginResponse(
        mfa_required=new.mfa_required, enrollment_required=new.enrollment_required
    )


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


@router.post(
    "/auth/mfa/enroll/start",
    operation_id="post_auth_mfa_enroll_start",
    response_model=s.EnrollmentStart,
    tags=["auth"],
    responses=PROBLEM,
    dependencies=[Depends(require_csrf)],
)
def enroll_start(request: Request, engine: EngineDep) -> s.EnrollmentStart:
    """A new authenticator secret, with a QR code to scan. Starting again replaces it."""
    result = service.enroll_start(engine, request.cookies.get(SESSION_COOKIE))
    qr = segno.make(result.uri, error="m").svg_data_uri(scale=5, border=2)
    return s.EnrollmentStart(secret=result.secret, uri=result.uri, qr_data_uri=qr)


@router.post(
    "/auth/mfa/enroll/confirm",
    operation_id="post_auth_mfa_enroll_confirm",
    response_model=s.Me,
    tags=["auth"],
    responses=PROBLEM,
    dependencies=[Depends(require_csrf)],
)
def enroll_confirm(
    payload: s.MfaRequest, request: Request, response: Response, engine: EngineDep
) -> s.Me:
    new = service.enroll_confirm(engine, request.cookies.get(SESSION_COOKIE), payload.code)
    _set_cookies(response, new)
    if new.identity is None:
        raise service.NO_SESSION
    return _me(new.identity)


@router.get(
    "/auth/providers",
    operation_id="get_auth_providers",
    response_model=s.AuthProviders,
    tags=["auth"],
)
def providers() -> s.AuthProviders:
    """Which sign-in methods are switched on, so the sign-in screen shows only those."""
    return s.AuthProviders(google=google.enabled(get_settings()))


GOOGLE_COOKIE = "google_flow"


@router.get(
    "/auth/google/start",
    operation_id="get_auth_google_start",
    status_code=302,
    tags=["auth"],
    responses=PROBLEM,
)
def google_start() -> Response:
    settings = get_settings()
    if not google.enabled(settings):
        raise AuthError(404, "google_disabled", "Google sign-in is not switched on.")
    flow = google.new_flow()
    response = RedirectResponse(google.authorization_url(settings, flow), status_code=302)
    response.set_cookie(
        GOOGLE_COOKIE,
        google.flow_cookie(flow),
        max_age=600,
        httponly=True,
        samesite="lax",  # Google sends the person back with a normal link click
        secure=settings.environment != "local",
        path="/api/v1/auth/google",
    )
    return response


@router.get(
    "/auth/google/callback",
    operation_id="get_auth_google_callback",
    status_code=302,
    tags=["auth"],
    responses=PROBLEM,
)
def google_callback(
    request: Request,
    engine: EngineDep,
    client: GoogleDep,
    code: str = "",
    state: str = "",
    error: str = "",
) -> Response:
    """Google sends the person back here. Any failure goes back to /login with ?error=."""
    settings = get_settings()

    def back(destination: str, new: service.NewSession | None = None) -> Response:
        response = RedirectResponse(destination, status_code=302)
        response.delete_cookie(GOOGLE_COOKIE, path="/api/v1/auth/google")
        if new is not None:
            _set_cookies(response, new)
        return response

    if not google.enabled(settings):
        return back("/login?error=google_disabled")
    flow = google.read_flow_cookie(request.cookies.get(GOOGLE_COOKIE))
    if error or not code or flow is None or state != flow.state:
        return back("/login?error=google_state")
    try:
        id_token = client.exchange_code(code, flow.verifier)
        claims = google.verify_id_token(
            id_token, client.signing_key(id_token), settings.google_client_id, flow.nonce
        )
        new = service.google_sign_in(
            engine, claims.email, claims.sub, request.headers.get("user-agent")
        )
    except google.GoogleError as failure:
        return back(f"/login?error={failure.code}")
    except AuthError as failure:
        return back(f"/login?error={failure.code}")
    if new.enrollment_required:
        return back("/login?step=enroll", new)
    return back("/login?step=code" if new.mfa_required else "/", new)
