"""PR-B: the topic chips follow the Inbox search (GET /messages/topic-counts?q=).

Spec: .claude/reports/realmode-bugs-plan.md PR-B step 5 and acceptance tests 5-7. The count uses
the same escaped ilike as the list (subject, from_addr, from_name). Invented mail only.
"""

import logging
from collections.abc import Callable
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from apps.api.main import app
from tests.integration.helpers import API, Person, sign_in_fully
from tests.integration.test_messages import (  # noqa: F401  (fixtures)
    Admin,
    admin,
    api_uses_the_test_bucket,
    feed,
)
from zyrox.common.db import tenant_session
from zyrox.common.storage import ObjectStore
from zyrox.inbox import service as inbox


def _loaded(app_engine: Engine, store: ObjectStore, account: Any) -> None:
    for name in ("gmail_reply_plain", "hindi", "html_only"):
        feed(app_engine, store, account, name)


def _list_total(web: TestClient, **params: str) -> int:
    return len(web.get(f"{API}/messages", params={**params, "limit": 100}).json()["items"])


def test_counts_with_q_match_the_list_with_the_same_q(
    app_engine: Engine,
    store: ObjectStore,
    admin: Admin,  # noqa: F811
) -> None:
    person, account = admin
    _loaded(app_engine, store, account)
    web = TestClient(app)
    sign_in_fully(web, person)
    counts = web.get(f"{API}/messages/topic-counts", params={"q": "refund"}).json()
    assert counts["All"] == _list_total(web, q="refund") == 1
    assert web.get(f"{API}/messages/topic-counts").json()["All"] == 3


def test_q_matches_the_sender_address_and_name_like_the_list(
    app_engine: Engine,
    store: ObjectStore,
    admin: Admin,  # noqa: F811
) -> None:
    person, account = admin
    _loaded(app_engine, store, account)
    web = TestClient(app)
    sign_in_fully(web, person)
    for needle in ("asha@example.test", "ASHA RAO", "Asha"):
        counts = web.get(f"{API}/messages/topic-counts", params={"q": needle}).json()
        assert counts["All"] == _list_total(web, q=needle) >= 1


def test_an_empty_q_gives_the_same_counts_as_no_q(
    app_engine: Engine,
    store: ObjectStore,
    admin: Admin,  # noqa: F811
) -> None:
    person, account = admin
    _loaded(app_engine, store, account)
    web = TestClient(app)
    sign_in_fully(web, person)
    plain = web.get(f"{API}/messages/topic-counts").json()
    assert web.get(f"{API}/messages/topic-counts", params={"q": ""}).json() == plain


@pytest.mark.parametrize("needle", ["%", "_", "\\", "100%", "re_und", "%%"])
def test_wildcard_characters_in_q_are_literal(
    app_engine: Engine,
    store: ObjectStore,
    admin: Admin,  # noqa: F811
    needle: str,
) -> None:
    person, account = admin
    _loaded(app_engine, store, account)
    web = TestClient(app)
    sign_in_fully(web, person)
    counts = web.get(f"{API}/messages/topic-counts", params={"q": needle}).json()
    assert counts == {"All": 0}
    assert _list_total(web, q=needle) == 0


def test_q_combines_with_needs_you_and_range(
    app_engine: Engine,
    store: ObjectStore,
    admin: Admin,  # noqa: F811
) -> None:
    person, account = admin
    _loaded(app_engine, store, account)
    web = TestClient(app)
    sign_in_fully(web, person)
    today = web.get(f"{API}/messages/topic-counts", params={"q": "refund", "range": "today"})
    assert today.json()["All"] == 1
    # Unclassified mail never "needs you", so the flag removes it, and q cannot bring it back.
    needs = web.get(f"{API}/messages/topic-counts", params={"q": "refund", "needs_you": "true"})
    assert needs.json() == {"All": _list_total(web, q="refund", needs_you="true")}


def test_the_service_counts_accepts_q(
    app_engine: Engine,
    store: ObjectStore,
    admin: Admin,  # noqa: F811
) -> None:
    person, account = admin
    _loaded(app_engine, store, account)
    with tenant_session(app_engine, person.tenant_id) as session:
        assert inbox.counts(session, None, False, q="refund")["All"] == 1
        assert inbox.counts(session, None, False, q=None)["All"] == 3
        assert inbox.counts(session, None, False, q="100%")["All"] == 0


def test_another_tenants_mail_is_never_counted_with_q(
    app_engine: Engine,
    store: ObjectStore,
    admin: Admin,  # noqa: F811
    make_person: Callable[..., Person],
) -> None:
    person, account = admin
    _loaded(app_engine, store, account)
    other = make_person(role="agent")
    stranger = TestClient(app)
    sign_in_fully(stranger, other)
    assert stranger.get(f"{API}/messages/topic-counts", params={"q": "refund"}).json() == {"All": 0}
    assert person.tenant_id != other.tenant_id


def test_q_is_never_logged(
    app_engine: Engine,
    store: ObjectStore,
    admin: Admin,  # noqa: F811
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    person, account = admin
    _loaded(app_engine, store, account)
    web = TestClient(app)
    sign_in_fully(web, person)
    needle = "zz-search-needle-77"
    with caplog.at_level(logging.DEBUG):
        web.get(f"{API}/messages/topic-counts", params={"q": needle})
    captured = capsys.readouterr()
    # The test client's own request log (httpx) is not the app's log.
    app_logs = [r.getMessage() for r in caplog.records if not r.name.startswith("http")]
    assert not [m for m in app_logs if needle in m]
    assert needle not in captured.out + captured.err


def test_topic_counts_q_is_in_the_api_contract() -> None:
    schema = app.openapi()
    params = schema["paths"][f"{API}/messages/topic-counts"]["get"]["parameters"]
    q = next(p for p in params if p["name"] == "q")
    assert q["in"] == "query"
    assert q.get("required", False) is False
    assert {p["name"] for p in params} >= {"range", "needs_you", "q"}


def test_the_checked_in_openapi_and_client_know_q() -> None:
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    spec = (root / "openapi.json").read_text(encoding="utf-8")
    assert '"get_messages_topic_counts"' in spec
    import json

    paths = json.loads(spec)["paths"]
    names = [p["name"] for p in paths[f"{API}/messages/topic-counts"]["get"]["parameters"]]
    assert "q" in names
    client = (root / "apps/dashboard/src/api/schema.ts").read_text(encoding="utf-8")
    block = client.split("get_messages_topic_counts: {", 1)[1].split("responses", 1)[0]
    assert "q?: string" in block
