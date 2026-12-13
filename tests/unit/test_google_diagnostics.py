"""Google sign-in failures are logged by stage with a safe reason, and clock skew is tolerated.

No network and no database. The log line carries class names and short codes only: never the
code, state, nonce, verifier, token, secret, email, or any free text from Google or an exception.
"""

import logging
import time
from typing import Any

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from zyrox.auth import google
from zyrox.common.config import Settings

CLIENT_ID = "test-client-id.apps.googleusercontent.com"
SECRET = "client-secret-" + "s" * 12
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
CODE = "one-time-code-4f9a"
VERIFIER = "pkce-verifier-77c1"
NONCE = "the-nonce-value-91ab"
EMAIL = "person@example.test"
FREE_TEXT = "Bad Request: free text from Google"
SETTINGS = Settings(google_client_id=CLIENT_ID, google_client_secret=SECRET)


def claims(**changes: Any) -> dict[str, Any]:
    now = int(time.time())
    base: dict[str, Any] = {
        "iss": "https://accounts.google.com",
        "aud": CLIENT_ID,
        "sub": "google-sub-1",
        "email": EMAIL,
        "email_verified": True,
        "nonce": NONCE,
        "iat": now,
        "exp": now + 300,
    }
    base.update(changes)
    return base


def sign(key: Any = KEY, **changes: Any) -> str:
    return jwt.encode(claims(**changes), key, algorithm="RS256")


def warnings(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [r for r in caplog.records if r.levelno >= logging.WARNING]


def assert_one_safe_line(
    caplog: pytest.LogCaptureFixture, expected: str, forbidden: tuple[str, ...]
) -> None:
    found = warnings(caplog)
    assert len(found) == 1, [r.getMessage() for r in found]
    line = found[0].getMessage()
    assert expected in line, line
    for secret in (CODE, VERIFIER, NONCE, EMAIL, SECRET, FREE_TEXT, *forbidden):
        assert secret not in line, f"{secret!r} leaked into the log line"
    assert not found[0].exc_info, "no traceback: it could carry exception text"


def client_with(handler: Any) -> google.GoogleClient:
    return google.GoogleClient(SETTINGS, httpx.Client(transport=httpx.MockTransport(handler)))


# ---- (1) exchange stage ----------------------------------------------------------------------


@pytest.mark.parametrize("reason", ["invalid_grant", "invalid_client", "redirect_uri_mismatch"])
def test_a_refused_code_exchange_logs_the_status_and_googles_error_word(
    caplog: pytest.LogCaptureFixture, reason: str
) -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"error": reason, "error_description": FREE_TEXT})

    with caplog.at_level(logging.WARNING), pytest.raises(google.GoogleError) as raised:
        client_with(refuse).exchange_code(CODE, VERIFIER)
    assert raised.value.code == "google_failed"
    assert_one_safe_line(caplog, f"exchange http_400 {reason}", ())


def test_a_non_word_google_error_is_left_out_of_the_log(
    caplog: pytest.LogCaptureFixture,
) -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": "bad thing <script>", "message": FREE_TEXT})

    with caplog.at_level(logging.WARNING), pytest.raises(google.GoogleError):
        client_with(refuse).exchange_code(CODE, VERIFIER)
    assert_one_safe_line(caplog, "exchange http_401", ("<script>", "bad thing"))


def test_an_unreadable_error_body_still_logs_the_status(
    caplog: pytest.LogCaptureFixture,
) -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        return httpx.Response(502, text="<html>" + FREE_TEXT + "</html>")

    with caplog.at_level(logging.WARNING), pytest.raises(google.GoogleError):
        client_with(refuse).exchange_code(CODE, VERIFIER)
    assert_one_safe_line(caplog, "exchange http_502", ("<html>",))


def test_a_network_error_logs_network_and_no_exception_text(
    caplog: pytest.LogCaptureFixture,
) -> None:
    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("dns failure for host-secret.example")

    with caplog.at_level(logging.WARNING), pytest.raises(google.GoogleError) as raised:
        client_with(down).exchange_code(CODE, VERIFIER)
    assert raised.value.code == "google_failed"
    assert_one_safe_line(caplog, "exchange network", ("host-secret", "dns failure"))


def test_a_reply_without_an_id_token_logs_bad_reply(caplog: pytest.LogCaptureFixture) -> None:
    def odd(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"access_token": "should-not-be-logged-token"})

    with caplog.at_level(logging.WARNING), pytest.raises(google.GoogleError) as raised:
        client_with(odd).exchange_code(CODE, VERIFIER)
    assert raised.value.code == "google_failed"
    assert_one_safe_line(caplog, "exchange bad_reply", ("should-not-be-logged-token",))


def test_a_good_exchange_logs_no_warning(caplog: pytest.LogCaptureFixture) -> None:
    def ok(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"id_token": "a.b.c"})

    with caplog.at_level(logging.WARNING):
        assert client_with(ok).exchange_code(CODE, VERIFIER) == "a.b.c"
    assert warnings(caplog) == []


# ---- (1) key stage ---------------------------------------------------------------------------


class BrokenJwks:
    def __init__(self, error: Exception) -> None:
        self.error = error

    def __call__(self, url: str) -> "BrokenJwks":
        return self

    def get_signing_key_from_jwt(self, token: str) -> Any:
        raise self.error


@pytest.mark.parametrize(
    ("error", "name"),
    [
        (jwt.PyJWKClientError("secret key text"), "PyJWKClientError"),
        (httpx.ConnectError("secret key text"), "ConnectError"),
    ],
)
def test_a_key_fetch_failure_logs_the_exception_class_only(
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
    error: Exception,
    name: str,
) -> None:
    monkeypatch.setattr(jwt, "PyJWKClient", BrokenJwks(error))
    with caplog.at_level(logging.WARNING), pytest.raises(google.GoogleError) as raised:
        google.GoogleClient(SETTINGS).signing_key(sign())
    assert raised.value.code == "google_failed"
    assert_one_safe_line(caplog, f"key {name}", ("secret key text",))


# ---- (1) verify stage ------------------------------------------------------------------------

now = int(time.time())


@pytest.mark.parametrize(
    ("token_kwargs", "name"),
    [
        ({"exp": now - 86400, "iat": now - 172800}, "ExpiredSignatureError"),
        ({"aud": "another-app"}, "InvalidAudienceError"),
        ({"_key": OTHER_KEY}, "InvalidSignatureError"),
        ({"iat": now + 86400, "exp": now + 172800}, "ImmatureSignatureError"),
    ],
)
def test_a_token_that_fails_verification_logs_the_pyjwt_class_name(
    caplog: pytest.LogCaptureFixture, token_kwargs: dict[str, Any], name: str
) -> None:
    kwargs = dict(token_kwargs)
    key = kwargs.pop("_key", KEY)
    token = sign(key, **kwargs)
    with caplog.at_level(logging.WARNING), pytest.raises(google.GoogleError) as raised:
        google.verify_id_token(token, KEY.public_key(), CLIENT_ID, NONCE)
    assert raised.value.code == "google_failed"
    assert_one_safe_line(caplog, f"verify {name}", (token,))


def test_a_wrong_nonce_logs_nonce_without_either_value(caplog: pytest.LogCaptureFixture) -> None:
    token = sign(nonce="somebody-elses-nonce")
    with caplog.at_level(logging.WARNING), pytest.raises(google.GoogleError) as raised:
        google.verify_id_token(token, KEY.public_key(), CLIENT_ID, NONCE)
    assert raised.value.code == "google_failed"
    assert_one_safe_line(caplog, "verify nonce", ("somebody-elses-nonce", token))


def test_a_wrong_issuer_logs_issuer_without_the_value(caplog: pytest.LogCaptureFixture) -> None:
    token = sign(iss="https://evil-issuer.example")
    with caplog.at_level(logging.WARNING), pytest.raises(google.GoogleError) as raised:
        google.verify_id_token(token, KEY.public_key(), CLIENT_ID, NONCE)
    assert raised.value.code == "google_failed"
    assert_one_safe_line(caplog, "verify issuer", ("evil-issuer", token))


def test_an_unverified_email_stays_google_unverified(caplog: pytest.LogCaptureFixture) -> None:
    with pytest.raises(google.GoogleError) as raised:
        google.verify_id_token(sign(email_verified=False), KEY.public_key(), CLIENT_ID, NONCE)
    assert raised.value.code == "google_unverified"


# ---- (2) clock skew --------------------------------------------------------------------------


def test_a_good_token_logs_no_warning(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING):
        result = google.verify_id_token(sign(), KEY.public_key(), CLIENT_ID, NONCE)
    assert result.email == EMAIL
    assert warnings(caplog) == []


@pytest.mark.parametrize("field", ["iat", "nbf"])
def test_a_token_up_to_a_minute_in_the_future_is_accepted(field: str) -> None:
    token = sign(**{field: int(time.time()) + 45})
    assert google.verify_id_token(token, KEY.public_key(), CLIENT_ID, NONCE).sub == "google-sub-1"


@pytest.mark.parametrize("field", ["iat", "nbf"])
def test_a_token_five_minutes_in_the_future_is_refused(field: str) -> None:
    token = sign(**{field: int(time.time()) + 300})
    with pytest.raises(google.GoogleError) as raised:
        google.verify_id_token(token, KEY.public_key(), CLIENT_ID, NONCE)
    assert raised.value.code == "google_failed"


def test_an_expired_token_beyond_the_leeway_is_refused() -> None:
    token = sign(exp=int(time.time()) - 120, iat=int(time.time()) - 600)
    with pytest.raises(google.GoogleError):
        google.verify_id_token(token, KEY.public_key(), CLIENT_ID, NONCE)


@pytest.mark.parametrize(
    "changes",
    [{"aud": "another-app"}, {"iss": "https://evil.example"}, {"nonce": "somebody-elses"}],
)
def test_leeway_does_not_loosen_audience_issuer_or_nonce(changes: dict[str, Any]) -> None:
    with pytest.raises(google.GoogleError) as raised:
        google.verify_id_token(sign(**changes), KEY.public_key(), CLIENT_ID, NONCE)
    assert raised.value.code == "google_failed"
