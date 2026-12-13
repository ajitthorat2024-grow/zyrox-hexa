"""Shared request helpers: the database engine, the signed-in person and the CSRF check."""

from collections.abc import Callable
from functools import lru_cache
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy import Engine

from zyrox.auth import google, service, tokens
from zyrox.auth.errors import AuthError
from zyrox.auth.permissions import permissions_for
from zyrox.common.config import get_settings
from zyrox.common.db import make_engine
from zyrox.common.storage import ObjectStore
from zyrox.customer.cache import TtlCache
from zyrox.customer.connector import CustomerConnector, SourceConfig, open_connector

SESSION_COOKIE = "zyrox_session"
CSRF_COOKIE = "csrf_token"  # readable by the dashboard, which echoes it in X-CSRF-Token
CSRF_HEADER = "X-CSRF-Token"


@lru_cache
def _engine() -> Engine:
    return make_engine()


def get_engine() -> Engine:
    return _engine()


EngineDep = Annotated[Engine, Depends(get_engine)]


def current_identity(request: Request, engine: EngineDep) -> service.Identity:
    identity = service.load_identity(engine, request.cookies.get(SESSION_COOKIE))
    if identity is None:
        raise service.NO_SESSION
    return identity


IdentityDep = Annotated[service.Identity, Depends(current_identity)]


def require_csrf(request: Request) -> None:
    """Every change made with a session cookie must also carry the matching CSRF header."""
    parsed = service.parse_cookie(request.cookies.get(SESSION_COOKIE))
    if parsed is None:
        return  # no session: there is nothing a forged request could act on
    expected = tokens.csrf_token(tokens.hash_token(parsed[1]))
    if not tokens.csrf_valid_value(expected, request.headers.get(CSRF_HEADER, "")):
        raise AuthError(403, "csrf", "The request could not be verified. Reload and try again.")


def get_google() -> google.GoogleClient:
    return google.GoogleClient(get_settings())


GoogleDep = Annotated[google.GoogleClient, Depends(get_google)]


@lru_cache
def _store() -> ObjectStore:
    settings = get_settings()
    store = ObjectStore.from_settings(settings)
    if settings.environment == "local":
        store.ensure_bucket()  # production buckets are made by Terraform, never by the app
    return store


def get_store() -> ObjectStore:
    return _store()


StoreDep = Annotated[ObjectStore, Depends(get_store)]


def get_customer_opener() -> Callable[[SourceConfig], CustomerConnector]:
    """How a client's customer system is opened. Tests replace this with an in-memory fake."""
    return open_connector


@lru_cache
def _customer_cache() -> TtlCache:
    return TtlCache()  # one per process: 5 minutes, never shared between processes


def get_customer_cache() -> TtlCache:
    return _customer_cache()


def require_permission(permission: str) -> Callable[[service.Identity], service.Identity]:
    """The signed-in person, or 403 if their role lacks `permission`. The dashboard only hides
    buttons; this is the real check."""

    def check(identity: IdentityDep) -> service.Identity:
        if permission not in permissions_for(identity.role):
            raise AuthError(403, "forbidden", "Your role cannot do this.")
        return identity

    return check
