"""Session tokens, CSRF tokens, and encryption of stored secrets."""

import base64
import hashlib
import hmac
import secrets

from cryptography.fernet import Fernet, InvalidToken

from zyrox.common.config import get_settings


def _key(purpose: str) -> bytes:
    secret = get_settings().app_secret_key.get_secret_value().encode()
    return hashlib.sha256(purpose.encode() + b"\0" + secret).digest()


def new_session_token() -> str:
    return secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    """What is stored in the database. The token itself lives only in the cookie."""
    return hashlib.sha256(token.encode()).hexdigest()


def csrf_token(session_id: str) -> str:
    return hmac.new(_key("csrf"), session_id.encode(), hashlib.sha256).hexdigest()


def csrf_valid(session_id: str, supplied: str) -> bool:
    return hmac.compare_digest(csrf_token(session_id), supplied)


def csrf_valid_value(expected: str, supplied: str) -> bool:
    return hmac.compare_digest(expected, supplied)


def sign(value: str) -> str:
    """`value.signature`, so a cookie we set cannot be changed by the browser."""
    mac = hmac.new(_key("signed-cookie"), value.encode(), hashlib.sha256).hexdigest()
    return f"{value}.{mac}"


def unsign(signed: str) -> str | None:
    value, _, mac = signed.rpartition(".")
    expected = hmac.new(_key("signed-cookie"), value.encode(), hashlib.sha256).hexdigest()
    return value if value and hmac.compare_digest(mac, expected) else None


def _fernet() -> Fernet:
    return Fernet(base64.urlsafe_b64encode(_key("secrets")))


def encrypt_secret(plain: str) -> bytes:
    return _fernet().encrypt(plain.encode())


def decrypt_secret(stored: bytes) -> str | None:
    try:
        return _fernet().decrypt(stored).decode()
    except InvalidToken:
        return None
