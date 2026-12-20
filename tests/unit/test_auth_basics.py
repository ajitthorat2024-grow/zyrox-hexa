import base64
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest

from zyrox.auth import lockout, passwords, tokens, totp
from zyrox.common.config import Settings
from zyrox.common.db import make_engine, tenant_session

RFC_SECRET = base64.b32encode(b"12345678901234567890").decode()  # the RFC 6238 test key


def test_password_hash_verifies_only_the_right_password() -> None:
    stored = passwords.hash_password("correct horse battery")
    assert stored.startswith("$argon2id$")
    assert passwords.verify_password("correct horse battery", stored)
    assert not passwords.verify_password("correct horse batterz", stored)


def test_unknown_user_never_verifies_and_garbage_hash_is_refused() -> None:
    assert not passwords.verify_password("anything at all", None)
    assert not passwords.verify_password("anything at all", "not-a-hash")


def test_short_passwords_are_refused() -> None:
    with pytest.raises(ValueError, match="at least"):
        passwords.hash_password("short")


def test_five_failures_lock_the_account_for_fifteen_minutes() -> None:
    now = datetime(2026, 12, 3, 10, 0, tzinfo=UTC)
    state = lockout.after_success()
    for _ in range(4):
        state = lockout.after_failure(state, now)
        assert not lockout.is_locked(state, now)
    state = lockout.after_failure(state, now)
    assert state.failed_logins == 5
    assert lockout.is_locked(state, now + timedelta(minutes=14))
    assert not lockout.is_locked(state, now + timedelta(minutes=16))


def test_an_expired_lock_starts_counting_again() -> None:
    now = datetime(2026, 12, 3, 10, 0, tzinfo=UTC)
    locked = lockout.LockState(5, now - timedelta(minutes=1))
    assert lockout.after_failure(locked, now) == lockout.LockState(1, None)


@pytest.mark.parametrize(
    ("seconds", "code"), [(59, "287082"), (1111111109, "081804"), (1234567890, "005924")]
)
def test_totp_matches_the_rfc_6238_test_vectors(seconds: int, code: str) -> None:
    assert totp.verify(RFC_SECRET, code, None, now=seconds) == seconds // 30


def test_totp_rejects_wrong_old_malformed_and_reused_codes() -> None:
    assert totp.verify(RFC_SECRET, "287083", None, now=59) is None
    assert totp.verify(RFC_SECRET, "287082", None, now=59 + 300) is None  # five minutes later
    assert totp.verify(RFC_SECRET, "28708", None, now=59) is None
    assert totp.verify(RFC_SECRET, "abcdef", None, now=59) is None
    assert totp.verify(RFC_SECRET, "287082", 1, now=59) is None  # step 1 already used


def test_totp_secret_and_provisioning_uri() -> None:
    secret = totp.new_secret()
    assert len(secret) == 32 and secret != totp.new_secret()
    uri = totp.provisioning_uri(secret, "neha@acme-retail.example")
    assert uri.startswith("otpauth://totp/MailDesk%20AI%3Aneha%40acme-retail.example?secret=")


def test_stored_secrets_round_trip_and_are_not_plain() -> None:
    stored = tokens.encrypt_secret("JBSWY3DPEHPK3PXP")
    assert b"JBSWY3DPEHPK3PXP" not in stored
    assert tokens.decrypt_secret(stored) == "JBSWY3DPEHPK3PXP"
    assert tokens.decrypt_secret(b"garbage") is None


def test_session_tokens_are_random_and_stored_hashed() -> None:
    first, second = tokens.new_session_token(), tokens.new_session_token()
    assert first != second and len(first) >= 40
    assert tokens.hash_token(first) != first and len(tokens.hash_token(first)) == 64


def test_csrf_token_belongs_to_one_session() -> None:
    mine = tokens.csrf_token("session-1")
    assert tokens.csrf_valid("session-1", mine)
    assert not tokens.csrf_valid("session-2", mine)
    assert not tokens.csrf_valid("session-1", "forged")


def test_the_default_secret_key_is_refused_outside_local() -> None:
    assert Settings(environment="local").environment == "local"
    with pytest.raises(ValueError, match="APP_SECRET_KEY"):
        Settings(environment="production")
    assert Settings(environment="production", app_secret_key="x" * 40).environment == "production"


def test_tenant_session_needs_a_real_uuid() -> None:
    engine = make_engine("postgresql+psycopg://app:app@localhost:1/none")
    with pytest.raises(TypeError, match="UUID"), tenant_session(engine, "not-a-uuid"):  # type: ignore[arg-type]
        pass
    assert isinstance(uuid4(), UUID)
