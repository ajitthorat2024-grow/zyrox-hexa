"""Authenticator-app codes (TOTP, RFC 6238: SHA-1, 6 digits, 30 seconds)."""

import base64
import hashlib
import hmac
import secrets
import struct
import time
from urllib.parse import quote

STEP_SECONDS = 30
DIGITS = 6
WINDOW = 1  # also accept the previous and next 30 seconds, for clock drift


def new_secret() -> str:
    """A fresh base32 secret, as authenticator apps expect."""
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")


def _code(secret: str, step: int) -> str:
    key = base64.b32decode(secret + "=" * (-len(secret) % 8), casefold=True)
    digest = hmac.new(key, struct.pack(">Q", step), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    number = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
    return str(number % 10**DIGITS).zfill(DIGITS)


def code_at(secret: str, now: float) -> str:
    """The code an authenticator app shows at this moment (used by tests and the seed script)."""
    return _code(secret, current_step(now))


def current_step(now: float | None = None) -> int:
    return int((time.time() if now is None else now) // STEP_SECONDS)


def verify(
    secret: str, code: str, last_used_step: int | None, now: float | None = None
) -> int | None:
    """The step that matched, or None. A step already used is refused, so a code works once."""
    if len(code) != DIGITS or not code.isdigit():
        return None
    step_now = current_step(now)
    for step in range(step_now - WINDOW, step_now + WINDOW + 1):
        if hmac.compare_digest(_code(secret, step), code):
            if last_used_step is not None and step <= last_used_step:
                return None
            return step
    return None


def provisioning_uri(secret: str, email: str, issuer: str = "MailDesk AI") -> str:
    """What the QR code on the set-up screen encodes."""
    label = quote(f"{issuer}:{email}")
    return f"otpauth://totp/{label}?secret={secret}&issuer={quote(issuer)}"
