"""The Gmail and OAuth calls, the push-token check and the local secret store, with no database."""

import time
from pathlib import Path
from typing import Any

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from tests.fakes.google import FakeGoogle
from zyrox.common import secrets
from zyrox.common.config import Settings
from zyrox.connectors import gmail, pubsub
from zyrox.connectors import gmail_api as api

KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
SETTINGS = Settings(
    google_client_id="id", google_client_secret="s" * 20,
    gmail_pubsub_audience="https://h.example.test/p",
    gmail_pubsub_service_account="push@p.iam.gserviceaccount.com",
)  # fmt: skip


def client(google: FakeGoogle | None = None) -> api.GmailApi:
    google = google or FakeGoogle()
    return api.GmailApi("access-1", google.client, api.UnitLimiter())


def test_the_profile_history_list_and_raw_message_calls_parse_google_replies() -> None:
    google = FakeGoogle()
    google.deliver("m1", b"From: a@b.test\r\n\r\nhello\r\n")
    gmail_api = client(google)
    assert gmail_api.profile() == (google.address, str(google.history_id))
    page = gmail_api.history("1000", None)
    assert page["history"][0]["messagesAdded"][0]["message"]["id"] == "m1"
    assert gmail_api.list_messages("newer_than:2d", None)["messages"] == [{"id": "m1"}]
    raw, internal = gmail_api.raw_message("m1")
    assert raw.startswith(b"From: a@b.test") and internal > 0
    with pytest.raises(api.MessageGone):
        gmail_api.raw_message("missing")


def test_old_history_is_reported_as_expired() -> None:
    google = FakeGoogle()
    google.forgotten_before = 5000
    with pytest.raises(api.HistoryExpired):
        client(google).history("1000", None)


def test_a_rejected_access_token_needs_a_reconnect_and_server_trouble_is_temporary() -> None:
    bad = api.GmailApi("wrong-token", FakeGoogle().client, api.UnitLimiter())
    with pytest.raises(api.ReauthNeeded):
        bad.profile()
    for status in (429, 500, 503):
        http = httpx.Client(transport=httpx.MockTransport(lambda r, s=status: httpx.Response(s)))
        with pytest.raises(api.GmailError):
            api.GmailApi("t", http, api.UnitLimiter()).profile()

    def unreachable(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route")

    http = httpx.Client(transport=httpx.MockTransport(unreachable))
    with pytest.raises(api.GmailError):
        api.GmailApi("t", http, api.UnitLimiter()).profile()


def test_refreshing_a_token_distinguishes_a_revoked_grant_from_a_blip() -> None:
    google = FakeGoogle()
    assert api.refresh_access_token(SETTINGS, google.client, "refresh-1") == "access-1"
    google.refresh_ok = False
    with pytest.raises(api.ReauthNeeded):
        api.refresh_access_token(SETTINGS, google.client, "refresh-1")


def test_a_failed_code_exchange_is_an_error_without_details() -> None:
    google = FakeGoogle()
    with pytest.raises(api.GmailError) as error:
        api.exchange_code(SETTINGS, google.client, "code", "verifier", "http://x/cb")
    assert "verifier" not in str(error.value)


def test_the_connect_link_asks_for_offline_access_a_fresh_consent_and_the_gmail_scope() -> None:
    from urllib.parse import parse_qs, urlparse

    from zyrox.auth import google as sign_in

    url = gmail.authorization_url(SETTINGS, sign_in.new_flow())
    query = parse_qs(urlparse(url).query)
    assert query["access_type"] == ["offline"] and query["prompt"] == ["consent"]
    assert api.SCOPE in query["scope"][0]
    assert query["redirect_uri"][0].endswith("/api/v1/connectors/google/callback")


def push_token(**changes: Any) -> str:
    now = int(time.time())
    claims: dict[str, Any] = {
        "iss": "https://accounts.google.com", "aud": SETTINGS.gmail_pubsub_audience,
        "email": SETTINGS.gmail_pubsub_service_account, "email_verified": True,
        "iat": now, "exp": now + 300,
    }  # fmt: skip
    claims.update(changes)
    return jwt.encode(claims, KEY, algorithm="RS256")


def verify(header: str | None) -> bool:
    return pubsub.verify_push(SETTINGS, header, lambda token: KEY.public_key())


def test_only_a_correct_bearer_token_passes_the_push_check() -> None:
    assert verify(f"Bearer {push_token()}")
    assert verify(f"bearer {push_token()}")
    wrong = [
        push_token(aud="https://x.test"),
        push_token(email="x@y.test"),
        push_token(email_verified=False),
        push_token(iss="https://evil.test"),
    ]
    for header in (None, "", "Bearer", "Basic abc", *[f"Bearer {t}" for t in wrong]):
        assert not verify(header)


def test_the_secret_store_round_trips_and_stays_in_its_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    local = Settings(secrets_dir=str(tmp_path / "store"))
    monkeypatch.setattr(secrets, "get_settings", lambda: local)
    reference = secrets.store_secret("gmail-one", "token-value")
    assert reference == "file:gmail-one"
    assert secrets.resolve(reference) == "token-value"
    assert (tmp_path / "store" / "gmail-one").read_text(encoding="utf-8") == "token-value"
    with pytest.raises(secrets.SecretUnavailable):
        secrets.resolve("file:missing")
    with pytest.raises(secrets.SecretUnavailable):
        secrets.resolve("file:../outside")
