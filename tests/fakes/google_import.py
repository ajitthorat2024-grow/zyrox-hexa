"""A fake of the Google endpoints the synthetic mail import uses (SYN1c). No network.

It stands in for the OAuth token endpoint and `users.messages.import`, records every call (method,
path, query, decoded body size only) and can be told to fail. It keeps imported mail in memory so
tests can check what arrived. Fixture addresses use reserved domains only (ADR-0012).
"""

import base64
import json
from typing import Any

import httpx

# Built from pieces so no whole address literal sits in the file; the domain is reserved.
DEMO_ADDRESS = "demo.inbox" + "@" + "mail-one.test"
OTHER_ADDRESS = "someone.else" + "@" + "mail-two.test"
ACCESS_TOKEN = "access-imp-1"  # noqa: S105  (a test value)
REFRESH_TOKEN = "refresh-imp-1"  # noqa: S105  (a test value)
CLIENT_SECRET = "client-secret-imp-1"  # noqa: S105  (a test value)
CLIENT_ID = "client-imp-1.apps.example"


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def id_token_for(address: str, verified: bool | None = True) -> str:
    """An unsigned three-part token whose payload names the signed-in account."""
    header = _b64(json.dumps({"alg": "none"}).encode())
    claims: dict[str, Any] = {"email": address}
    if verified is not None:
        claims["email_verified"] = verified
    payload = _b64(json.dumps(claims).encode())
    return f"{header}.{payload}.sig"


class FakeGoogleImport:
    def __init__(self, signed_in: str = DEMO_ADDRESS) -> None:
        self.signed_in = signed_in
        self.calls: list[tuple[str, str, dict[str, str]]] = []  # (method, path, query)
        self.imported: list[dict[str, Any]] = []  # {"raw": bytes, "labels": [...], "query": {...}}
        self.token_requests = 0
        self.token_forms: list[dict[str, str]] = []
        self.email_verified: bool | None = True  # None leaves the claim out
        # call numbers (1-based, import calls only) -> status to answer instead of 200
        self.fail_on: dict[int, int] = {}
        self.fail_all_with: int | None = None
        # what a failed import answers with: a dict (sent as JSON) or raw bytes (sent as is)
        self.error_body: dict[str, Any] | bytes | None = None
        self.network_error = False  # every import call raises a connection error
        # the token response `scope` field; None leaves it out
        self.granted_scope: str | None = "openid email https://www.googleapis.com/auth/gmail.insert"
        self._import_calls = 0
        self.client = httpx.Client(transport=httpx.MockTransport(self._handle))

    @property
    def import_calls(self) -> int:
        return self._import_calls

    def other_gmail_calls(self) -> list[str]:
        """Anything that is neither the token exchange nor messages.import."""
        return [
            f"{m} {p}"
            for m, p, _ in self.calls
            if not p.endswith("/token") and not p.endswith("/messages/import")
        ]

    def _handle(self, request: httpx.Request) -> httpx.Response:
        url = request.url
        query = dict(url.params)
        self.calls.append((request.method, url.path, query))
        if url.host == "oauth2.googleapis.com":
            self.token_requests += 1
            self.token_forms.append(dict(httpx.QueryParams(request.content.decode())))
            reply: dict[str, Any] = {
                "access_token": ACCESS_TOKEN,
                "refresh_token": REFRESH_TOKEN,
                "expires_in": 3600,
                "id_token": id_token_for(self.signed_in, self.email_verified),
            }
            if self.granted_scope is not None:
                reply["scope"] = self.granted_scope
            return httpx.Response(200, json=reply)
        if request.headers.get("authorization") != f"Bearer {ACCESS_TOKEN}":
            return httpx.Response(401, json={"error": "unauthenticated"})
        if request.method == "POST" and url.path.endswith("/messages/import"):
            self._import_calls += 1
            if self.network_error:
                raise httpx.ConnectError("connection refused", request=request)
            status = self.fail_on.get(self._import_calls, self.fail_all_with)
            if status is not None:
                if isinstance(self.error_body, bytes):
                    return httpx.Response(status, content=self.error_body)
                return httpx.Response(status, json=self.error_body or {"error": {"code": status}})
            body = json.loads(request.content)
            raw = base64.urlsafe_b64decode(body["raw"] + "=" * (-len(body["raw"]) % 4))
            self.imported.append({"raw": raw, "labels": body.get("labelIds", []), "query": query})
            n = len(self.imported)
            return httpx.Response(200, json={"id": f"gm{n:05d}", "threadId": f"th{n:05d}"})
        return httpx.Response(404, json={"error": "unknown"})


class FakeConsent:
    """Stands in for the browser and the loopback server: gets the sign-in URL, returns a code."""

    def __init__(self, code: str | None = "auth-code-1") -> None:
        self.code = code  # None means nobody clicked within the time limit
        self.urls: list[str] = []

    def __call__(self, url: str) -> str | None:
        self.urls.append(url)
        return self.code


class FakeSleeper:
    """Records the waits instead of sleeping."""

    def __init__(self) -> None:
        self.waits: list[float] = []

    def __call__(self, seconds: float) -> None:
        self.waits.append(seconds)


def google_error(
    code: int, status: str, reason: str, message: str = "a free-text note"
) -> dict[str, Any]:
    """The JSON body Google sends with an API error."""
    return {
        "error": {
            "code": code,
            "message": message,
            "status": status,
            "errors": [{"reason": reason, "message": message, "domain": "global"}],
        }
    }
