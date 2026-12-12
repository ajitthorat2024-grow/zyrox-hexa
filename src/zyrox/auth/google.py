"""Sign in with Google (OpenID Connect, authorization-code flow with PKCE).

Off unless GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET are both set. Google only proves who the
person is: they must already have an account here, and the same authenticator rules apply.
"""

import base64
import hashlib
import json
import logging
import re
import secrets
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

import httpx
import jwt

from zyrox.auth import tokens
from zyrox.common.config import Settings

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"  # noqa: S105  (a public URL, not a secret)
JWKS_URL = "https://www.googleapis.com/oauth2/v3/certs"
log = logging.getLogger(__name__)
_WORD = re.compile(r"[A-Za-z0-9_]{1,64}")
LEEWAY_SECONDS = 60  # clock skew between us and Google (also covers nbf)
ISSUERS = ("https://accounts.google.com", "accounts.google.com")


class GoogleError(Exception):
    """Something failed in the Google flow. `code` is shown to the dashboard as ?error=."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Flow:
    state: str
    nonce: str
    verifier: str

    @property
    def challenge(self) -> str:
        digest = hashlib.sha256(self.verifier.encode()).digest()
        return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


@dataclass(frozen=True)
class Claims:
    sub: str
    email: str
    email_verified: bool


def enabled(settings: Settings) -> bool:
    return bool(settings.google_client_id and settings.google_client_secret.get_secret_value())


def redirect_uri(settings: Settings) -> str:
    return f"{settings.public_base_url.rstrip('/')}/api/v1/auth/google/callback"


def new_flow() -> Flow:
    return Flow(secrets.token_urlsafe(24), secrets.token_urlsafe(24), secrets.token_urlsafe(48))


def flow_cookie(flow: Flow) -> str:
    return tokens.sign(
        base64.urlsafe_b64encode(
            json.dumps([flow.state, flow.nonce, flow.verifier]).encode()
        ).decode()
    )


def read_flow_cookie(cookie: str | None) -> Flow | None:
    value = tokens.unsign(cookie) if cookie else None
    if value is None:
        return None
    try:
        state, nonce, verifier = json.loads(base64.urlsafe_b64decode(value.encode()))
    except (ValueError, TypeError):
        return None
    return Flow(state, nonce, verifier)


def authorization_url(settings: Settings, flow: Flow) -> str:
    query = {
        "client_id": settings.google_client_id,
        "redirect_uri": redirect_uri(settings),
        "response_type": "code",
        "scope": "openid email",
        "state": flow.state,
        "nonce": flow.nonce,
        "code_challenge": flow.challenge,
        "code_challenge_method": "S256",
        "prompt": "select_account",
    }
    return f"{AUTH_URL}?{urlencode(query)}"


def _http_reason(response: httpx.Response) -> str:
    """ "http_400 invalid_grant": the status and Google's error word, never its free text."""
    reason = f"http_{response.status_code}"
    try:
        word = response.json().get("error")
    except (ValueError, AttributeError):
        return reason
    if isinstance(word, str) and _WORD.fullmatch(word):
        reason += f" {word}"
    return reason


class GoogleClient:
    """The two calls to Google. Tests replace this class, so nothing needs the internet."""

    def __init__(self, settings: Settings, http: httpx.Client | None = None) -> None:
        self.settings = settings
        self.http = http or httpx.Client(timeout=10)

    def exchange_code(self, code: str, verifier: str) -> str:
        """Trade the one-time code for Google's signed ID token."""
        try:
            response = self.http.post(
                TOKEN_URL,
                data={
                    "code": code,
                    "client_id": self.settings.google_client_id,
                    "client_secret": self.settings.google_client_secret.get_secret_value(),
                    "redirect_uri": redirect_uri(self.settings),
                    "grant_type": "authorization_code",
                    "code_verifier": verifier,
                },
            )
        except httpx.HTTPError as error:
            log.warning("google sign-in failed: exchange network")
            raise GoogleError("google_failed") from error
        if response.status_code >= 400:
            log.warning("google sign-in failed: exchange %s", _http_reason(response))
            raise GoogleError("google_failed")
        try:
            return str(response.json()["id_token"])
        except (KeyError, ValueError, TypeError) as error:
            log.warning("google sign-in failed: exchange bad_reply")
            raise GoogleError("google_failed") from error

    def signing_key(self, id_token: str) -> Any:
        try:
            return jwt.PyJWKClient(JWKS_URL).get_signing_key_from_jwt(id_token).key
        except (jwt.PyJWTError, httpx.HTTPError, OSError) as error:
            log.warning("google sign-in failed: key %s", type(error).__name__)
            raise GoogleError("google_failed") from error


def verify_id_token(id_token: str, key: Any, client_id: str, nonce: str) -> Claims:
    """Check Google's signature, issuer, audience, expiry and our nonce."""
    try:
        data = jwt.decode(
            id_token,
            key,
            algorithms=["RS256"],
            audience=client_id,
            leeway=LEEWAY_SECONDS,
            options={"require": ["exp", "iat", "iss", "aud", "sub"]},
        )
    except jwt.PyJWTError as error:
        log.warning("google sign-in failed: verify %s", type(error).__name__)
        raise GoogleError("google_failed") from error
    if data.get("iss") not in ISSUERS:
        log.warning("google sign-in failed: verify issuer")
        raise GoogleError("google_failed")
    if data.get("nonce") != nonce:
        log.warning("google sign-in failed: verify nonce")
        raise GoogleError("google_failed")
    if not data.get("email") or data.get("email_verified") is not True:
        raise GoogleError("google_unverified")
    return Claims(str(data["sub"]), str(data["email"]), True)
