"""The few Gmail and Google OAuth calls the connector needs, over plain HTTPS (ADR-0009).

No Google client library: five endpoints are easier to read, fake and audit than a dependency.
Errors are turned into small exceptions that carry no response text (it can contain mail data).
Tests give `GmailApi` an `httpx.Client` with a fake transport, so nothing here needs the internet.
"""

import base64
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import httpx

from zyrox.common.config import Settings

API = "https://gmail.googleapis.com/gmail/v1/users/me"
TOKEN_URL = "https://oauth2.googleapis.com/token"  # noqa: S105  (a public URL, not a secret)
# Read-only: the connector never labels, marks, moves or sends (ADR-0012).
SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
TIMEOUT_SECONDS = 30.0

# Google's cost of each call in quota units (Developer Guide 9.1); the limit is 6,000 a minute.
COST_PROFILE, COST_HISTORY, COST_LIST, COST_GET, COST_WATCH = 1, 2, 5, 60, 100
UNITS_PER_MINUTE = 6000


class ReauthNeeded(Exception):
    """Google refused the refresh token (revoked, password reset, app removed). A person must
    reconnect the mailbox; retrying cannot help."""


class HistoryExpired(Exception):
    """history.list answered 404: the bookmark is older than Gmail keeps."""


class MessageGone(Exception):
    """The message was deleted between listing and fetching."""


class OutOfBudget(Exception):
    """This mailbox has used its quota for now. Stop, and carry on at the next check."""


class GmailError(Exception):
    """Any other failure (network, 5xx, 429). Temporary: the job retries with back-off."""


class UnitLimiter:
    """A bucket that refills continuously up to `per_minute` units. `take` never waits."""

    def __init__(
        self, per_minute: int = UNITS_PER_MINUTE, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self.capacity = float(per_minute)
        self._rate = per_minute / 60.0
        self._clock = clock
        self._level = self.capacity
        self._stamp = clock()

    def take(self, units: int) -> bool:
        now = self._clock()
        self._level = min(self.capacity, self._level + (now - self._stamp) * self._rate)
        self._stamp = now
        if self._level < units:
            return False
        self._level -= units
        return True


_LIMITERS: dict[str, UnitLimiter] = {}


def limiter_for(account_id: str) -> UnitLimiter:
    """One bucket per mailbox in this process (one worker in M3; see ADR-0009)."""
    return _LIMITERS.setdefault(account_id, UnitLimiter())


@dataclass(frozen=True)
class Tokens:
    access_token: str
    refresh_token: str | None
    id_token: str
    scope: str


def exchange_code(
    settings: Settings, http: httpx.Client, code: str, verifier: str, redirect_uri: str
) -> Tokens:
    """Trade the one-time code for tokens. Raises GmailError if Google refuses."""
    try:
        response = http.post(
            TOKEN_URL,
            data={
                "code": code,
                "client_id": settings.google_client_id,
                "client_secret": settings.google_client_secret.get_secret_value(),
                "redirect_uri": redirect_uri,
                "grant_type": "authorization_code",
                "code_verifier": verifier,
            },
            timeout=TIMEOUT_SECONDS,
        )
        response.raise_for_status()
        data = response.json()
        return Tokens(
            str(data["access_token"]),
            data.get("refresh_token"),
            str(data.get("id_token", "")),
            str(data.get("scope", "")),
        )
    except (httpx.HTTPError, KeyError, ValueError):
        raise GmailError("code exchange failed") from None


def refresh_access_token(settings: Settings, http: httpx.Client, refresh_token: str) -> str:
    try:
        response = http.post(
            TOKEN_URL,
            data={
                "client_id": settings.google_client_id,
                "client_secret": settings.google_client_secret.get_secret_value(),
                "refresh_token": refresh_token,
                "grant_type": "refresh_token",
            },
            timeout=TIMEOUT_SECONDS,
        )
    except httpx.HTTPError:
        raise GmailError("token refresh failed") from None
    if response.status_code == 400:
        try:
            refused = response.json().get("error") == "invalid_grant"
        except ValueError:
            refused = False
        if refused:
            raise ReauthNeeded
    if response.status_code != 200:
        raise GmailError("token refresh failed")
    try:
        return str(response.json()["access_token"])
    except (KeyError, ValueError):
        raise GmailError("token refresh failed") from None


class GmailApi:
    def __init__(self, access_token: str, http: httpx.Client, limiter: UnitLimiter) -> None:
        self._headers = {"Authorization": f"Bearer {access_token}"}
        self._http = http
        self._limiter = limiter

    def _call(
        self, method: str, path: str, cost: int, params: dict[str, Any] | None = None,
        body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:  # fmt: skip
        if not self._limiter.take(cost):
            raise OutOfBudget
        try:
            response = self._http.request(
                method, f"{API}{path}", params=params, json=body, headers=self._headers,
                timeout=TIMEOUT_SECONDS,
            )  # fmt: skip
        except httpx.HTTPError:
            raise GmailError("request failed") from None
        if response.status_code == 404:
            raise MessageGone
        if response.status_code == 401:
            raise ReauthNeeded
        if response.status_code != 200:
            raise GmailError(f"status {response.status_code}")  # 429 and 5xx: try again later
        try:
            result: dict[str, Any] = response.json()
        except ValueError:
            raise GmailError("unreadable response") from None
        return result

    def profile(self) -> tuple[str, str]:
        """(email address, current history id)."""
        data = self._call("GET", "/profile", COST_PROFILE)
        return str(data["emailAddress"]), str(data["historyId"])

    def history(self, start: str, page_token: str | None) -> dict[str, Any]:
        """Messages added to INBOX after `start`. Raises HistoryExpired on 404."""
        params: dict[str, Any] = {
            "startHistoryId": start,
            "historyTypes": "messageAdded",
            "labelId": "INBOX",
        }
        if page_token:
            params["pageToken"] = page_token
        try:
            return self._call("GET", "/history", COST_HISTORY, params)
        except MessageGone:
            raise HistoryExpired from None

    def list_messages(self, query: str, page_token: str | None) -> dict[str, Any]:
        params: dict[str, Any] = {"q": query}
        if page_token:
            params["pageToken"] = page_token
        try:
            return self._call("GET", "/messages", COST_LIST, params)
        except MessageGone:
            return {}

    def raw_message(self, message_id: str) -> tuple[bytes, int]:
        """(the message as RFC 822 bytes, internalDate in milliseconds)."""
        data = self._call("GET", f"/messages/{message_id}", COST_GET, {"format": "raw"})
        raw = base64.urlsafe_b64decode(str(data["raw"]) + "=" * (-len(str(data["raw"])) % 4))
        return raw, int(data.get("internalDate", 0))

    def watch(self, topic: str) -> tuple[str, int]:
        """Ask Gmail to publish INBOX changes to `topic`. Returns (history id, expiry in ms)."""
        data = self._call(
            "POST", "/watch", COST_WATCH,
            body={"topicName": topic, "labelIds": ["INBOX"], "labelFilterBehavior": "INCLUDE"},
        )  # fmt: skip
        return str(data["historyId"]), int(data["expiration"])
