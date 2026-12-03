"""Shared helpers for the sign-in tests."""

import time
from dataclasses import dataclass
from uuid import UUID

from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from zyrox.auth import totp

PASSWORD = "a-long-test-password"  # noqa: S105
API = "/api/v1"


@dataclass(frozen=True)
class Person:
    email: str
    password: str
    secret: str
    tenant_id: UUID


def events(owner_engine: Engine, tenant_id: UUID) -> list[tuple[str, str]]:
    with owner_engine.connect() as connection:
        rows = connection.execute(
            text("select action, result from audit_events where tenant_id = :t order by id"),
            {"t": tenant_id},
        )
        return [(row.action, row.result) for row in rows]


def code(person: Person, seconds_ahead: int = 0) -> str:
    return totp.code_at(person.secret, time.time() + seconds_ahead)


def login(client: TestClient, person: Person, password: str | None = None) -> int:
    body = {"email": person.email, "password": password or person.password, "remember": False}
    status: int = client.post(f"{API}/auth/login", json=body).status_code
    return status


def csrf(client: TestClient) -> dict[str, str]:
    return {"X-CSRF-Token": client.cookies.get("csrf_token") or ""}


def sign_in_fully(client: TestClient, person: Person, seconds_ahead: int = 0) -> None:
    assert login(client, person) == 200
    response = client.post(
        f"{API}/auth/mfa/verify", json={"code": code(person, seconds_ahead)}, headers=csrf(client)
    )
    assert response.status_code == 200, response.text
