"""Check that a push to our webhook really came from our Pub/Sub subscription (ADR-0009).

The subscription signs each call with a Google ID token for the service account we named. We check
Google's signature, the issuer, that the audience is our endpoint, and that the token is for that
service account. Anything else is refused. Never log the token.
"""

from collections.abc import Callable
from typing import Any

import httpx
import jwt

from zyrox.auth.google import ISSUERS, JWKS_URL
from zyrox.common.config import Settings

SigningKey = Callable[[str], Any]

_jwks = jwt.PyJWKClient(JWKS_URL)


def google_signing_key(token: str) -> Any:
    return _jwks.get_signing_key_from_jwt(token).key


def verify_push(settings: Settings, authorization: str | None, signing_key: SigningKey) -> bool:
    audience, service_account = (
        settings.gmail_pubsub_audience,
        settings.gmail_pubsub_service_account,
    )
    if not audience or not service_account:
        return False  # push is not set up, so nothing can be trusted
    scheme, _, token = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not token:
        return False
    try:
        claims = jwt.decode(
            token,
            signing_key(token),
            algorithms=["RS256"],
            audience=audience,
            options={"require": ["exp", "iat", "iss", "aud"]},
        )
    except (jwt.PyJWTError, httpx.HTTPError, OSError):
        return False
    return (
        claims.get("iss") in ISSUERS
        and claims.get("email_verified") is True
        and claims.get("email") == service_account
    )
