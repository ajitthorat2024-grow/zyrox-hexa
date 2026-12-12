"""One-off import of the invented demo mail into the demo Gmail inbox (SYN1c). Local only.

Uses Google's `messages.import` and nothing else. It asks for the insert scope only, here in
scripts/, never in the running product (whose Gmail scope stays read-only). Output is counts only:
no token, secret, subject, body or address is ever printed or logged.

`run_import` takes everything from outside (HTTP client, browser step, sleeper, file paths), so a
test can drive it with a fake Google. `real_wiring` builds the real ones.
"""

import base64
import hashlib
import json
import os
import re
import secrets as stdlib_secrets
import sys
import threading
import webbrowser
from collections import Counter
from collections.abc import Callable, Sequence
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlencode, urlparse

import httpx

from zyrox.synthetic.emails import SyntheticEmail
from zyrox.synthetic.mime import to_mime

INSERT_SCOPE = "https://www.googleapis.com/auth/gmail.insert"
SCOPES = ("openid", "email", INSERT_SCOPE)
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"  # noqa: S105  (an address, not a secret)
IMPORT_URL = "https://gmail.googleapis.com/gmail/v1/users/me/messages/import"
HOST = "127.0.0.1"
PORT = 8765
REDIRECT_URI = f"http://{HOST}:{PORT}/callback"
CONSENT_TIMEOUT_SECONDS = 300

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PROGRESS = ROOT / "local-mail" / "synthetic" / "imported.json"
DEFAULT_SECRETS_ROOT = ROOT / ".secrets"
DEFAULT_TOKEN = DEFAULT_SECRETS_ROOT / "synthetic-gmail-token"

PACE_SECONDS = 0.25
MAX_TRIES = 5  # for one mail, only on 429 and 5xx
MAX_WAIT_SECONDS = 60.0
STOP_AFTER_FAILURES_IN_A_ROW = 5

_WORD = re.compile(r"[A-Za-z0-9_]{1,64}")
Consent = Callable[[str], str | None]


def _say(message: str) -> None:
    print(message)


def _refuse(message: str) -> int:
    print(message, file=sys.stderr)
    return 2


def _verified_email_from_id_token(id_token: str) -> str:
    """The signed-in address (lower case), or "" when absent or not marked verified by Google."""
    parts = id_token.split(".")
    if len(parts) < 2:
        return ""
    payload = parts[1] + "=" * (-len(parts[1]) % 4)
    try:
        claims = json.loads(base64.urlsafe_b64decode(payload))
    except ValueError:
        return ""
    if not isinstance(claims, dict) or claims.get("email_verified") is not True:
        return ""
    value = claims.get("email")
    return value.strip().lower() if isinstance(value, str) else ""


def _write_private(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(text)
    os.chmod(path, 0o600)


def _inside(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
    except (ValueError, OSError):
        return False
    return True


def _challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).decode().rstrip("=")


def _sign_in_url(client_id: str, state: str, verifier: str) -> str:
    query = {
        "client_id": client_id,
        "redirect_uri": REDIRECT_URI,
        "response_type": "code",
        "scope": " ".join(SCOPES),
        "state": state,
        "code_challenge": _challenge(verifier),
        "code_challenge_method": "S256",
        "access_type": "offline",
        "prompt": "consent",
    }
    return f"{AUTH_URL}?{urlencode(query)}"


def _exchange_code(
    http: httpx.Client, client_id: str, client_secret: str, code: str, verifier: str
) -> dict[str, Any] | None:
    try:
        response = http.post(
            TOKEN_URL,
            data={
                "code": code,
                "client_id": client_id,
                "client_secret": client_secret,
                "redirect_uri": REDIRECT_URI,
                "code_verifier": verifier,
                "grant_type": "authorization_code",
            },
        )
        if response.status_code != 200:
            return None
        body = response.json()
    except (httpx.HTTPError, ValueError):
        return None
    return body if isinstance(body, dict) else None


def _load_progress(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    return {str(k): str(v) for k, v in data.items()}


def _save_progress(path: Path, done: dict[str, str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(json.dumps(done, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(temp, path)


def _failure_label(response: httpx.Response) -> str:
    """ "403 PERMISSION_DENIED insufficientPermissions": code, Google's status and first reason.

    Only short code-like words are kept; Google's free-text message is never read.
    """
    parts = [str(response.status_code)]
    try:
        error = response.json().get("error")
    except (ValueError, AttributeError):
        error = None
    if isinstance(error, dict):
        status = error.get("status")
        errors = error.get("errors")
        first = errors[0] if isinstance(errors, list) and errors else None
        reason = first.get("reason") if isinstance(first, dict) else None
        parts.extend(w for w in (status, reason) if isinstance(w, str) and _WORD.fullmatch(w))
    return " ".join(parts)


def _import_one(
    http: httpx.Client, access_token: str, raw: bytes, sleep: Callable[[float], None]
) -> tuple[str | None, str]:
    """(Gmail id, "") when stored, else (None, why). Retries 429 and 5xx only."""
    body = {"raw": base64.urlsafe_b64encode(raw).decode(), "labelIds": ["INBOX", "UNREAD"]}
    params = {"internalDateSource": "receivedTime", "neverMarkSpam": "true"}
    headers = {"Authorization": f"Bearer {access_token}"}
    why = "no reply"
    for attempt in range(MAX_TRIES):
        try:
            response = http.post(IMPORT_URL, params=params, json=body, headers=headers)
        except httpx.HTTPError:
            return None, "network error"
        if response.status_code == 200:
            try:
                found = response.json().get("id")
            except ValueError:
                return None, "200 unreadable reply"
            if isinstance(found, str):
                return found, ""
            return None, "200 unreadable reply"
        why = _failure_label(response)
        retryable = response.status_code == 429 or response.status_code >= 500
        if not retryable or attempt == MAX_TRIES - 1:
            return None, why
        sleep(min(2.0 ** (attempt + 1), MAX_WAIT_SECONDS))
    return None, why


def _print_reasons(reasons: Counter[str]) -> None:
    for why, count in reasons.most_common():
        print(f"{why}: {count}", file=sys.stderr)


def run_import(
    *,
    address: str,
    client_id: str,
    client_secret: str,
    http: httpx.Client,
    consent: Consent,
    sleep: Callable[[float], None],
    progress_path: Path,
    token_path: Path,
    secrets_root: Path = DEFAULT_SECRETS_ROOT,
    emails: Sequence[SyntheticEmail],
    limit: int | None = None,
    dry_run: bool = False,
) -> int:
    """Import the not-yet-imported mail. Returns 0 done, 1 stopped by failures, 2 refused."""
    if not client_id or not client_secret:
        return _refuse("The Google client id and secret are not set (see the runbook).")
    if ".secrets" not in token_path.parts or not _inside(token_path, secrets_root):
        return _refuse("The token file must be inside the .secrets folder.")

    done = _load_progress(progress_path)
    pending = [e for e in emails if e.key not in done]
    if limit:
        pending = pending[:limit]
    if dry_run:
        _say(f"dry run: {len(pending)} to import, {len(done)} already done; nothing was sent")
        return 0

    state = stdlib_secrets.token_urlsafe(16)
    verifier = stdlib_secrets.token_urlsafe(64)  # 86 characters
    code = consent(_sign_in_url(client_id, state, verifier))
    if not code:
        return _refuse("No sign-in was completed in time. Nothing was imported.")
    tokens = _exchange_code(http, client_id, client_secret, code, verifier)
    if tokens is None or not isinstance(tokens.get("access_token"), str):
        return _refuse("Google did not accept the sign-in. Nothing was imported.")
    signed_in = _verified_email_from_id_token(str(tokens.get("id_token", "")))
    if not signed_in or signed_in != address.strip().lower():
        return _refuse("The signed-in Google account is not the demo account. Nothing imported.")
    granted = tokens.get("scope")
    if isinstance(granted, str) and INSERT_SCOPE not in granted.split():
        return _refuse(
            "The insert permission was not granted. Tick it on the Google consent screen"
            " (or add it to the consent screen's scopes) and run again."
        )
    refresh = tokens.get("refresh_token")
    if isinstance(refresh, str) and refresh:
        _write_private(token_path, refresh)

    access_token = str(tokens["access_token"])
    imported = failed = in_a_row = 0
    reasons: Counter[str] = Counter()
    for mail in pending:
        gmail_id, why = _import_one(http, access_token, to_mime(mail, address), sleep)
        if gmail_id is None:
            failed += 1
            in_a_row += 1
            reasons[why] += 1
            if in_a_row >= STOP_AFTER_FAILURES_IN_A_ROW:
                print(
                    f"Stopped after {in_a_row} failures in a row: {imported} imported,"
                    f" {failed} failed. Run again to continue.",
                    file=sys.stderr,
                )
                _print_reasons(reasons)
                return 1
        else:
            in_a_row = 0
            imported += 1
            done[mail.key] = gmail_id
            _save_progress(progress_path, done)
        sleep(PACE_SECONDS)
    _say(
        f"imported {imported}, failed {failed}, already done before this run {len(done) - imported}"
    )
    _print_reasons(reasons)
    return 0 if failed == 0 else 1


# --- the real wiring (not used by tests) ---


def _catcher(result: dict[str, str]) -> type[BaseHTTPRequestHandler]:
    """A request handler that drops Google's redirect query into `result`."""

    class Catcher(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            if parsed.path != "/callback":
                self.send_response(404)
                self.end_headers()
                return
            result.update({k: v[0] for k, v in parse_qs(parsed.query).items()})
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(b"Done. You can close this tab and go back to the terminal.")

        def log_message(self, format: str, *args: Any) -> None:
            return  # no request lines (they hold the code)

    return Catcher


def browser_consent(url: str) -> str | None:
    """Open the browser, wait on 127.0.0.1 for Google's redirect, return the code (or None)."""
    wanted = parse_qs(urlparse(url).query).get("state", [""])[0]
    result: dict[str, str] = {}
    server = HTTPServer((HOST, PORT), _catcher(result))
    server.timeout = 1.0
    stop_at = threading.Event()
    timer = threading.Timer(CONSENT_TIMEOUT_SECONDS, stop_at.set)
    timer.start()
    try:
        webbrowser.open(url)
        while not stop_at.is_set() and "code" not in result and "error" not in result:
            server.handle_request()
    finally:
        timer.cancel()
        server.server_close()
    if result.get("state") != wanted:
        return None
    return result.get("code")


def real_wiring() -> dict[str, Any]:
    """The real client id and secret (same settings the Gmail connector uses), HTTP, paths."""
    import time

    from zyrox.common.config import get_settings

    settings = get_settings()
    return {
        "client_id": settings.google_client_id,
        "client_secret": settings.google_client_secret.get_secret_value(),
        "http": httpx.Client(timeout=30.0),
        "consent": browser_consent,
        "sleep": time.sleep,
        "progress_path": DEFAULT_PROGRESS,
        "token_path": DEFAULT_TOKEN,
        "secrets_root": DEFAULT_SECRETS_ROOT,
    }
