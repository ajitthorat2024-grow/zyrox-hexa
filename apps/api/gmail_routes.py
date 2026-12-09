"""Connect a Gmail mailbox (admin) and receive Gmail's push notifications (ADR-0009)."""

from typing import Annotated, Any

import httpx
from fastapi import APIRouter, Depends, Header, Request, Response
from fastapi.responses import RedirectResponse

from apps.api import schemas as s
from apps.api.deps import EngineDep, require_permission
from zyrox.auth import google, service
from zyrox.auth.errors import AuthError
from zyrox.common.config import get_settings
from zyrox.common.db import tenant_session
from zyrox.connectors import gmail, pubsub
from zyrox.connectors import gmail_api as api

router = APIRouter()
PROBLEM: dict[int | str, dict[str, Any]] = {"4XX": {"model": s.Problem}}
COOKIE = "gmail_flow"
COOKIE_PATH = "/api/v1/connectors/google"
Manager = Annotated[service.Identity, Depends(require_permission("connectors:manage"))]


class GoogleOAuth:
    """The two outside calls of the connect flow. Tests replace this class."""

    def __init__(self) -> None:
        self.settings = get_settings()

    def exchange(self, code: str, verifier: str) -> api.Tokens:
        with httpx.Client() as http:
            return api.exchange_code(
                self.settings, http, code, verifier, gmail.redirect_uri(self.settings)
            )

    def signing_key(self, id_token: str) -> Any:
        return google.GoogleClient(self.settings).signing_key(id_token)


def get_oauth() -> GoogleOAuth:
    return GoogleOAuth()


def get_push_key() -> pubsub.SigningKey:
    return pubsub.google_signing_key


OAuthDep = Annotated[GoogleOAuth, Depends(get_oauth)]
PushKeyDep = Annotated[pubsub.SigningKey, Depends(get_push_key)]


@router.get(
    "/api/v1/connectors/google/start",
    operation_id="get_connectors_google_start",
    status_code=302,
    tags=["connectors"],
    responses=PROBLEM,
)
def connect_start(who: Manager) -> Response:
    settings = get_settings()
    if not google.enabled(settings):
        raise AuthError(404, "google_disabled", "Google is not switched on.")
    flow = google.new_flow()
    response = RedirectResponse(gmail.authorization_url(settings, flow), status_code=302)
    response.set_cookie(
        COOKIE, google.flow_cookie(flow), max_age=600, httponly=True, samesite="lax",
        secure=settings.environment != "local", path=COOKIE_PATH,
    )  # fmt: skip
    return response


@router.get(
    "/api/v1/connectors/google/callback",
    operation_id="get_connectors_google_callback",
    status_code=302,
    tags=["connectors"],
    responses=PROBLEM,
)
def connect_callback(
    request: Request,
    engine: EngineDep,
    who: Manager,
    oauth: OAuthDep,
    code: str = "",
    state: str = "",
    error: str = "",
) -> Response:
    """Google sends the admin back here. Every outcome goes back to /connectors."""
    settings = get_settings()

    def back(result: str) -> Response:
        response = RedirectResponse(f"/connectors?{result}", status_code=302)
        response.delete_cookie(COOKIE, path=COOKIE_PATH)
        return response

    flow = google.read_flow_cookie(request.cookies.get(COOKIE))
    if error or not code or flow is None or state != flow.state:
        return back("error=gmail_state")
    try:
        tokens = oauth.exchange(code, flow.verifier)
        claims = google.verify_id_token(
            tokens.id_token, oauth.signing_key(tokens.id_token), settings.google_client_id,
            flow.nonce,
        )  # fmt: skip
        if api.SCOPE not in tokens.scope.split():
            return back("error=gmail_scope")
        if not tokens.refresh_token:
            return back("error=gmail_no_refresh_token")
        account_id = gmail.connect_account(
            engine, who.tenant_id, claims.email, tokens.refresh_token
        )
    except google.GoogleError as failure:
        return back(f"error={failure.code}")
    except Exception:
        return back("error=gmail_failed")
    with tenant_session(engine, who.tenant_id) as session:
        service.audit(
            session, who.tenant_id, "connector.gmail.connect", "ok", who.user_id,
            {"account_id": str(account_id)},
        )  # fmt: skip
    return back("connected=gmail")


@router.post(
    "/hooks/gmail/pubsub",
    operation_id="post_hooks_gmail_pubsub",
    status_code=204,
    tags=["connectors"],
    responses=PROBLEM,
)
def pubsub_push(
    payload: dict[str, Any],
    engine: EngineDep,
    key: PushKeyDep,
    authorization: Annotated[str | None, Header()] = None,
) -> Response:
    """Verify, record, answer 204. Never calls Gmail: a worker does the sync."""
    settings = get_settings()
    if not settings.gmail_pubsub_audience:
        raise AuthError(404, "push_disabled", "Gmail push is not switched on.")
    if not pubsub.verify_push(settings, authorization, key):
        raise AuthError(401, "bad_token", "The request could not be verified.")
    target = gmail.push_target(engine, payload)
    if target is not None:
        gmail.queue_sync_for_push(engine, *target)
    # Unknown mailbox or unreadable note: still 204, or Pub/Sub would resend it for days.
    return Response(status_code=204)
