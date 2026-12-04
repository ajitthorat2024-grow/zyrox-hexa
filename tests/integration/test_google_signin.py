"""Sign in with Google: off by default, and safe when on. No test here talks to Google."""

import time
from collections.abc import Callable, Iterator
from typing import Any
from urllib.parse import parse_qs, urlparse

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from apps.api import auth_routes
from apps.api.deps import get_google
from apps.api.main import app
from tests.integration.helpers import API, Person, csrf, events
from zyrox.auth import google, totp
from zyrox.common.config import Settings

CLIENT_ID = "test-client-id.apps.googleusercontent.com"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


class FakeGoogle(google.GoogleClient):
    """Signs tokens locally and never touches the network."""

    def __init__(self, settings: Settings) -> None:
        super().__init__(settings)
        self.token = ""

    def exchange_code(self, code: str, verifier: str) -> str:
        return self.token

    def signing_key(self, id_token: str) -> Any:
        return KEY.public_key()


@pytest.fixture
def google_on(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeGoogle]:
    settings = Settings(google_client_id=CLIENT_ID, google_client_secret="x" * 20)
    monkeypatch.setattr(auth_routes, "get_settings", lambda: settings)
    fake = FakeGoogle(settings)
    app.dependency_overrides[get_google] = lambda: fake
    yield fake
    app.dependency_overrides.pop(get_google, None)


def token(email: str, nonce: str, **changes: Any) -> str:
    now = int(time.time())
    claims: dict[str, Any] = {
        "iss": "https://accounts.google.com",
        "aud": CLIENT_ID,
        "sub": "google-sub-1",
        "email": email,
        "email_verified": True,
        "nonce": nonce,
        "iat": now,
        "exp": now + 300,
    }
    claims.update(changes)
    return jwt.encode(claims, changes.pop("_key", KEY), algorithm="RS256")


def begin(client: TestClient) -> tuple[str, str]:
    """Click "Continue with Google": returns the state and nonce Google would echo back."""
    response = client.get(f"{API}/auth/google/start", follow_redirects=False)
    assert response.status_code == 302
    query = parse_qs(urlparse(response.headers["location"]).query)
    return query["state"][0], query["nonce"][0]


def finish(client: TestClient, state: str) -> tuple[str, str | None]:
    response = client.get(
        f"{API}/auth/google/callback", params={"code": "c", "state": state}, follow_redirects=False
    )
    assert response.status_code == 302
    return response.headers["location"], response.cookies.get("zyrox_session")


def test_google_is_off_until_it_is_configured(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Whatever the developer has in .env, this test sees an unconfigured Google.
    unconfigured = Settings(google_client_id="", google_client_secret="")
    monkeypatch.setattr(auth_routes, "get_settings", lambda: unconfigured)
    assert client.get(f"{API}/auth/providers").json() == {"google": False}
    refused = client.get(f"{API}/auth/google/start", follow_redirects=False)
    assert (refused.status_code, refused.json()["code"]) == (404, "google_disabled")
    back = client.get(f"{API}/auth/google/callback", params={"code": "c", "state": "s"})
    assert back.history[0].headers["location"] == "/login?error=google_disabled"


def test_the_start_redirect_carries_the_protections(
    client: TestClient, google_on: FakeGoogle
) -> None:
    assert client.get(f"{API}/auth/providers").json() == {"google": True}
    response = client.get(f"{API}/auth/google/start", follow_redirects=False)
    url = urlparse(response.headers["location"])
    query = {k: v[0] for k, v in parse_qs(url.query).items()}
    assert url.netloc == "accounts.google.com"
    assert query["client_id"] == CLIENT_ID
    assert query["redirect_uri"] == "http://localhost:3000/api/v1/auth/google/callback"
    assert query["code_challenge_method"] == "S256" and query["scope"] == "openid email"
    assert len(query["state"]) >= 24 and len(query["nonce"]) >= 24
    assert "httponly" in response.headers["set-cookie"].lower()


def test_an_admin_with_an_authenticator_signs_in_with_google_then_a_code(
    client: TestClient,
    google_on: FakeGoogle,
    make_person: Callable[..., Person],
    owner_engine: Engine,
) -> None:
    admin = make_person(mfa=True, role="admin")
    state, nonce = begin(client)
    google_on.token = token(admin.email, nonce)
    destination, _ = finish(client, state)
    assert destination == "/login?step=code"
    assert client.get(f"{API}/me").status_code == 401  # Google alone is not enough
    code = totp.code_at(admin.secret, time.time())
    assert (
        client.post(f"{API}/auth/mfa/verify", json={"code": code}, headers=csrf(client)).status_code
        == 200
    )
    with owner_engine.connect() as connection:
        linked = connection.execute(
            text("select google_sub from users where lower(email) = lower(:e)"), {"e": admin.email}
        ).scalar_one()
    assert linked == "google-sub-1"
    assert ("auth.google", "ok") in events(owner_engine, admin.tenant_id)


def test_google_leads_an_unenrolled_admin_to_enrollment_and_others_straight_in(
    client: TestClient, google_on: FakeGoogle, make_person: Callable[..., Person]
) -> None:
    admin = make_person(mfa=False, role="admin")
    state, nonce = begin(client)
    google_on.token = token(admin.email, nonce)
    assert finish(client, state)[0] == "/login?step=enroll"

    agent = make_person(mfa=False, role="agent")
    other = TestClient(app)
    state, nonce = begin(other)
    google_on.token = token(agent.email, nonce, sub="google-sub-2")
    assert finish(other, state)[0] == "/"
    assert other.get(f"{API}/me").status_code == 200


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({"nonce": "somebody-elses"}, "google_failed"),
        ({"aud": "another-app"}, "google_failed"),
        ({"iss": "https://evil.example"}, "google_failed"),
        ({"exp": 1}, "google_failed"),
        ({"email_verified": False}, "google_unverified"),
    ],
)
def test_a_bad_google_token_is_refused(
    client: TestClient,
    google_on: FakeGoogle,
    make_person: Callable[..., Person],
    changes: dict[str, Any],
    expected: str,
) -> None:
    person = make_person(mfa=True, role="admin")
    state, nonce = begin(client)
    google_on.token = token(person.email, **{"nonce": nonce, **changes})
    destination, session = finish(client, state)
    assert destination == f"/login?error={expected}"
    assert session is None


def test_a_token_signed_by_someone_else_is_refused(
    client: TestClient, google_on: FakeGoogle, make_person: Callable[..., Person]
) -> None:
    person = make_person(mfa=True, role="admin")
    state, nonce = begin(client)
    forged = jwt.encode(
        {
            "iss": "https://accounts.google.com",
            "aud": CLIENT_ID,
            "sub": "x",
            "email": person.email,
            "email_verified": True,
            "nonce": nonce,
            "iat": int(time.time()),
            "exp": int(time.time()) + 300,
        },
        OTHER_KEY,
        algorithm="RS256",
    )
    google_on.token = forged
    assert finish(client, state)[0] == "/login?error=google_failed"


def test_the_state_must_match_and_a_missing_flow_is_refused(
    client: TestClient, google_on: FakeGoogle
) -> None:
    begin(client)
    assert finish(client, "not-the-state")[0] == "/login?error=google_state"
    assert finish(TestClient(app), "anything")[0] == "/login?error=google_state"  # no cookie


def test_google_needs_an_existing_account_and_the_same_google_user(
    client: TestClient,
    google_on: FakeGoogle,
    make_person: Callable[..., Person],
    owner_engine: Engine,
) -> None:
    state, nonce = begin(client)
    google_on.token = token("nobody@example.test", nonce)
    assert finish(client, state)[0] == "/login?error=google_no_account"

    person = make_person(mfa=True, role="admin")
    with owner_engine.begin() as connection:
        connection.execute(
            text("update users set google_sub = 'someone-else' where lower(email) = lower(:e)"),
            {"e": person.email},
        )
    state, nonce = begin(client)
    google_on.token = token(person.email, nonce)
    assert finish(client, state)[0] == "/login?error=google_mismatch"
    assert ("auth.google", "failed") in events(owner_engine, person.tenant_id)
