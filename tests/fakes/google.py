"""A small fake of the Google endpoints the Gmail connector uses. No test needs the internet.

It keeps a mailbox in memory: messages, and a history list that grows as mail arrives. It can
page history, forget old history (so history.list answers 404), refuse a refresh token, and it
records every call so tests can see what was (not) asked for.
"""

import base64
import json
from typing import Any

import httpx

ADDRESS = "support-box@gmail.test"


class FakeGoogle:
    def __init__(self, address: str = ADDRESS) -> None:
        self.address = address
        self.messages: dict[str, bytes] = {}
        self.history: list[tuple[int, str]] = []  # (history id, message id)
        self.history_id = 1000
        self.forgotten_before = 0  # start ids below this answer 404
        self.page_size = 2
        self.refresh_ok = True
        self.watch_expires_ms = 1_900_000_000_000
        self.calls: list[str] = []
        self.valid_refresh_token = "refresh-1"  # noqa: S105  (a test value)
        self.client = httpx.Client(transport=httpx.MockTransport(self._handle))

    # --- the mailbox ---
    def deliver(self, message_id: str, data: bytes) -> None:
        self.history_id += 1
        self.messages[message_id] = data
        self.history.append((self.history_id, message_id))

    def delete(self, message_id: str) -> None:
        self.messages.pop(message_id, None)

    def count(self, prefix: str) -> int:
        return sum(1 for call in self.calls if call.startswith(prefix))

    # --- the endpoints ---
    def _json(self, data: dict[str, Any], status: int = 200) -> httpx.Response:
        return httpx.Response(status, json=data)

    def _handle(self, request: httpx.Request) -> httpx.Response:
        url, method = request.url, request.method
        path = url.path
        self.calls.append(f"{method} {path}")
        if url.host == "oauth2.googleapis.com":
            form = dict(x.split("=", 1) for x in request.content.decode().split("&"))
            if form.get("grant_type") == "refresh_token":
                ok = self.refresh_ok and form.get("refresh_token", "").endswith(
                    self.valid_refresh_token
                )
                return (
                    self._json({"access_token": "access-1", "expires_in": 3600})
                    if ok
                    else self._json({"error": "invalid_grant"}, 400)
                )
            return self._json({"error": "unsupported"}, 400)
        if request.headers.get("authorization") != "Bearer access-1":
            return self._json({"error": "unauthenticated"}, 401)
        params = dict(url.params)
        if path.endswith("/profile"):
            return self._json({"emailAddress": self.address, "historyId": str(self.history_id)})
        if path.endswith("/history"):
            start = int(params["startHistoryId"])
            if start < self.forgotten_before:
                return self._json({"error": "notFound"}, 404)
            rows = [(h, m) for h, m in self.history if h > start]
            offset = int(params.get("pageToken", "0"))
            page = rows[offset : offset + self.page_size]
            body: dict[str, Any] = {
                "history": [
                    {"id": str(h), "messagesAdded": [{"message": {"id": m, "labelIds": ["INBOX"]}}]}
                    for h, m in page
                ],
                "historyId": str(self.history_id),
            }
            if offset + self.page_size < len(rows):
                body["nextPageToken"] = str(offset + self.page_size)
            return self._json(body)
        if path.endswith("/messages") and method == "GET":
            ids = [{"id": m} for m in self.messages]
            offset = int(params.get("pageToken", "0"))
            body = {"messages": ids[offset : offset + self.page_size]}
            if offset + self.page_size < len(ids):
                body["nextPageToken"] = str(offset + self.page_size)
            return self._json(body)
        if "/messages/" in path:
            message_id = path.rsplit("/", 1)[1]
            if message_id not in self.messages:
                return self._json({"error": "notFound"}, 404)
            raw = base64.urlsafe_b64encode(self.messages[message_id]).decode().rstrip("=")
            return self._json({"id": message_id, "raw": raw, "internalDate": "1796900000000"})
        if path.endswith("/watch"):
            topic = json.loads(request.content)["topicName"]
            assert topic
            return self._json(
                {"historyId": str(self.history_id), "expiration": str(self.watch_expires_ms)}
            )
        return self._json({"error": "unknown"}, 404)
