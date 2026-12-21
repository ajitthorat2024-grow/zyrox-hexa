# ruff: noqa: F811  (pytest fixtures are imported and then requested by name)
"""PR 6 (.claude/reports/plan-pr6-audit.md): the audit list and CSV export are real.

Spec: docs/03-api-contract.md (Audit), docs/01-product-spec.md S7, decisions-log 2026-12-20 "Audit
export". Defaults taken (a later change shows up as a failing test):
- admin and supervisor may list and export; agent, reviewer, ml_lead get 403; no session is 401.
- The LIST shows decision events only (compose.decided with mode auto_send -> auto_replied,
  send.blocked or a stored result `blocked` -> blocked, review.approved -> approved). The EXPORT
  covers every action. Channel, customer and topic come from subject_type and the detail keys
  `channel`, `customer_ref`, `topic`; blank when missing. result_text is a role phrase, no name.
- Dates are IST days, inclusive. `from` after `to` is 422 `bad_range`. The export needs both, at
  most 31 days (else 422 `range_too_long`) and at most MAX_ROWS rows (else 422 `too_many_rows`).
- A good export writes one `audit.exported` row before streaming (row_count = data lines, bounded
  by id <= max_event_id, so the row is not in its own file). The text of `q` is never stored, only
  `q_used`. A refused export writes nothing. A null trace_id shows as an empty string.
- The list `limit` clamps to 1..100; a bad cursor is 400 `bad_cursor`; `q` over 100 chars is 422.
"""

import base64
import logging
from collections.abc import Callable, Iterator
from datetime import date, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from apps.api.main import app
from tests.integration.audit_helpers import (
    HEADER,
    add_event,
    add_many,
    all_audit_text,
    at,
    exported_rows,
    ist_today,
    parse_csv,
    user_id,
)
from tests.integration.conftest import make_person  # noqa: F401  (fixture)
from tests.integration.helpers import API, Person, sign_in_fully
from zyrox.audit_log import service

Make = Callable[..., tuple[Person, TestClient]]
D = date(2026, 3, 10)
LIST = f"{API}/audit-events"
EXPORT = f"{API}/audit-events/export.csv"


@pytest.fixture
def desk(make_person: Callable[..., Person]) -> Iterator[Make]:
    def make(role: str = "admin") -> tuple[Person, TestClient]:
        person = make_person(role=role)
        client = TestClient(app)
        sign_in_fully(client, person)
        return person, client

    yield make


def export(client: TestClient, start: date | None = D, end: date | None = D, **extra: Any) -> Any:
    params: dict[str, Any] = {**extra}
    if start:
        params["from"] = start.isoformat()
    if end:
        params["to"] = end.isoformat()
    return client.get(EXPORT, params=params)


def items(response: Any) -> list[dict[str, Any]]:
    assert response.status_code == 200, response.text
    return list(response.json()["items"])


# ---- who may ----------------------------------------------------------------------------


@pytest.mark.parametrize("role", ["admin", "supervisor"])
def test_admin_and_supervisor_may_list_and_export(desk: Make, role: str) -> None:
    _, client = desk(role)
    assert client.get(LIST).status_code == 200
    assert export(client).status_code == 200


@pytest.mark.parametrize("role", ["agent", "reviewer", "ml_lead"])
def test_other_roles_get_403_on_list_and_export(
    desk: Make, owner_engine: Engine, role: str
) -> None:
    person, client = desk(role)
    for response in (client.get(LIST), export(client)):
        assert response.status_code == 403, response.text
        assert response.json()["code"] == "forbidden"
    assert exported_rows(owner_engine, person.tenant_id) == []


def test_no_session_is_401_on_both() -> None:
    anon = TestClient(app)
    assert anon.get(LIST).status_code == 401
    assert anon.get(EXPORT, params={"from": "2026-03-10", "to": "2026-03-10"}).status_code == 401


# ---- list: shape, order, paging ---------------------------------------------------------


def test_the_list_shows_a_decision_with_its_fields_and_no_audit_row_is_written(
    desk: Make, owner_engine: Engine
) -> None:
    person, client = desk("admin")
    trace = f"trace-{uuid4().hex[:8]}"
    event = add_event(
        owner_engine,
        person.tenant_id,
        when=at(D, 9, 30),
        trace_id=trace,
        detail={
            "mode": "auto_send",
            "channel": "chat",
            "customer_ref": "cust-17",
            "topic": "refund",
        },
    )
    before = all_audit_text(owner_engine, person.tenant_id)
    response = client.get(LIST, params={"from": "2026-03-10", "to": "2026-03-10"})
    (row,) = items(response)
    assert row["id"] == str(event)
    assert row["channel"] == "chat" and row["customer"] == "cust-17" and row["topic"] == "refund"
    assert row["result"] == "auto_replied" and row["result_text"] == "Auto-replied"
    assert row["trace_id"] == trace
    assert row["at"].startswith("2026-03-10T09:30")
    assert response.headers.get("X-Trace-Id")
    assert response.json()["next_cursor"] is None
    assert all_audit_text(owner_engine, person.tenant_id) == before
    assert exported_rows(owner_engine, person.tenant_id) == []


def test_channel_comes_from_the_subject_type_when_the_detail_has_none(
    desk: Make, owner_engine: Engine
) -> None:
    person, client = desk("admin")
    add_event(owner_engine, person.tenant_id, when=at(D, 8), subject_type="inbound_message")
    add_event(owner_engine, person.tenant_id, when=at(D, 7), subject_type="conversation")
    rows = items(client.get(LIST, params={"from": "2026-03-10", "to": "2026-03-10"}))
    assert [r["channel"] for r in rows] == ["email", "chat"]
    assert [r["customer"] for r in rows] == ["", ""] and [r["topic"] for r in rows] == ["", ""]


def test_a_null_trace_id_is_an_empty_string(desk: Make, owner_engine: Engine) -> None:
    person, client = desk("admin")
    add_event(owner_engine, person.tenant_id, when=at(D), trace_id=None)
    (row,) = items(client.get(LIST, params={"from": "2026-03-10", "to": "2026-03-10"}))
    assert row["trace_id"] == ""


def test_only_decision_events_are_listed_and_each_maps_to_its_result(
    desk: Make, owner_engine: Engine
) -> None:
    person, client = desk("admin")
    t = person.tenant_id
    add_event(owner_engine, t, when=at(D, 1), action="compose.decided")
    add_event(owner_engine, t, when=at(D, 2), action="send.blocked", result="blocked")
    add_event(owner_engine, t, when=at(D, 3), action="review.approved", actor_kind="user")
    add_event(owner_engine, t, when=at(D, 4), action="customer.linked")
    add_event(owner_engine, t, when=at(D, 5), action="auth.login", subject_type="user")
    rows = items(client.get(LIST, params={"from": "2026-03-10", "to": "2026-03-10"}))
    assert [(r["result"], r["result_text"]) for r in rows] == [
        ("approved", "Approved by a person"),
        ("blocked", "Blocked"),
        ("auto_replied", "Auto-replied"),
    ]


def test_a_stored_blocked_result_is_listed_as_blocked(desk: Make, owner_engine: Engine) -> None:
    person, client = desk("admin")
    add_event(
        owner_engine,
        person.tenant_id,
        when=at(D),
        result="blocked",
        detail={"mode": "auto_send"},
    )
    (row,) = items(client.get(LIST, params={"from": "2026-03-10", "to": "2026-03-10"}))
    assert row["result"] == "blocked"


def test_newest_first_and_every_row_once_across_pages_even_with_equal_times(
    desk: Make, owner_engine: Engine
) -> None:
    person, client = desk("admin")
    t = person.tenant_id
    add_many(owner_engine, t, 7, at(D, 12))  # seven rows share one `at`
    add_many(owner_engine, t, 2, at(D, 13))
    add_many(owner_engine, t, 3, at(D, 11))
    seen: list[dict[str, Any]] = []
    cursor: str | None = None
    for _ in range(10):
        params: dict[str, Any] = {"limit": 3, "from": "2026-03-10", "to": "2026-03-10"}
        if cursor:
            params["cursor"] = cursor
        body = client.get(LIST, params=params).json()
        seen += body["items"]
        cursor = body["next_cursor"]
        if cursor is None:
            break
    ids = [int(r["id"]) for r in seen]
    assert len(ids) == 12 and len(set(ids)) == 12
    times = [r["at"] for r in seen]
    assert times == sorted(times, reverse=True)
    ties = [i for r, i in zip(seen, ids, strict=True) if r["at"].startswith("2026-03-10T12")]
    assert ties == sorted(ties, reverse=True)


def test_limit_is_clamped_to_100(desk: Make, owner_engine: Engine) -> None:
    person, client = desk("admin")
    add_many(owner_engine, person.tenant_id, 105, at(D))
    body = client.get(LIST, params={"limit": 1000, "from": "2026-03-10", "to": "2026-03-10"})
    assert len(items(body)) == 100
    assert body.json()["next_cursor"]


@pytest.mark.parametrize("cursor", ["not-base64!!", "bm90LWEtY3Vyc29y", "AAAA"])
def test_a_malformed_cursor_is_400_bad_cursor(desk: Make, cursor: str) -> None:
    _, client = desk("admin")
    response = client.get(LIST, params={"cursor": cursor})
    assert response.status_code == 400, response.text
    assert response.json()["code"] == "bad_cursor"


def test_a_tampered_cursor_with_a_nul_or_bad_id_is_400(desk: Make) -> None:
    _, client = desk("admin")
    for raw in ("2026-03-10T09:00:00+00:00|1\x00", "2026-03-10T09:00:00+00:00|abc", "nonsense|1"):
        cursor = base64.urlsafe_b64encode(raw.encode()).decode()
        response = client.get(LIST, params={"cursor": cursor})
        assert response.status_code == 400, (raw, response.text)
        assert response.json()["code"] == "bad_cursor"


# ---- list: filters ----------------------------------------------------------------------


def test_channel_and_result_filters_narrow_the_list(desk: Make, owner_engine: Engine) -> None:
    person, client = desk("admin")
    t = person.tenant_id
    add_event(owner_engine, t, when=at(D, 1), subject_type="inbound_message")
    add_event(owner_engine, t, when=at(D, 2), subject_type="conversation")
    add_event(owner_engine, t, when=at(D, 3), action="send.blocked", result="blocked")
    base = {"from": "2026-03-10", "to": "2026-03-10"}
    assert [r["channel"] for r in items(client.get(LIST, params={**base, "channel": "chat"}))] == [
        "chat"
    ]
    assert len(items(client.get(LIST, params={**base, "channel": "email"}))) == 2
    blocked = items(client.get(LIST, params={**base, "result": "blocked"}))
    assert [r["result"] for r in blocked] == ["blocked"]
    assert len(items(client.get(LIST, params={**base, "result": "approved"}))) == 0


def test_unknown_channel_or_result_is_422(desk: Make) -> None:
    _, client = desk("admin")
    assert client.get(LIST, params={"channel": "fax"}).status_code == 422
    assert client.get(LIST, params={"result": "maybe"}).status_code == 422


def test_q_matches_a_trace_id_or_a_customer_ref_exactly(desk: Make, owner_engine: Engine) -> None:
    person, client = desk("admin")
    t = person.tenant_id
    add_event(owner_engine, t, when=at(D, 1), trace_id="trace-aaa-1", detail={"mode": "auto_send"})
    add_event(
        owner_engine,
        t,
        when=at(D, 2),
        trace_id="trace-bbb-2",
        detail={"mode": "auto_send", "customer_ref": "cust-42"},
    )
    base = {"from": "2026-03-10", "to": "2026-03-10"}
    assert [
        r["trace_id"] for r in items(client.get(LIST, params={**base, "q": "trace-aaa-1"}))
    ] == ["trace-aaa-1"]
    assert [r["customer"] for r in items(client.get(LIST, params={**base, "q": "cust-42"}))] == [
        "cust-42"
    ]
    # exact and case-sensitive: a part or another case matches nothing
    assert items(client.get(LIST, params={**base, "q": "trace-aaa"})) == []
    assert items(client.get(LIST, params={**base, "q": "CUST-42"})) == []


@pytest.mark.parametrize("q", ["%", "_", "trace-%", "trace-aaa-_", "%-1"])
def test_percent_and_underscore_in_q_are_not_wildcards(
    desk: Make, owner_engine: Engine, q: str
) -> None:
    person, client = desk("admin")
    add_event(owner_engine, person.tenant_id, when=at(D), trace_id="trace-aaa-1")
    assert items(client.get(LIST, params={"q": q, "from": "2026-03-10", "to": "2026-03-10"})) == []


def test_q_over_100_characters_is_422(desk: Make) -> None:
    _, client = desk("admin")
    assert client.get(LIST, params={"q": "x" * 101}).status_code == 422
    assert client.get(LIST, params={"q": "x" * 100}).status_code == 200


# ---- IST day boundaries -----------------------------------------------------------------


def test_ist_day_boundaries_on_the_list(desk: Make, owner_engine: Engine) -> None:
    person, client = desk("admin")
    t = person.tenant_id
    before = add_event(owner_engine, t, when=at(D - timedelta(days=1), 18, 29), trace_id="before")
    start = add_event(owner_engine, t, when=at(D - timedelta(days=1), 18, 30), trace_id="start")
    last = add_event(owner_engine, t, when=at(D, 18, 29), trace_id="last")
    after = add_event(owner_engine, t, when=at(D, 18, 31), trace_id="after")
    rows = items(client.get(LIST, params={"from": "2026-03-10", "to": "2026-03-10"}))
    got = {r["id"] for r in rows}
    assert got == {str(start), str(last)}
    assert str(before) not in got and str(after) not in got
    # `to` alone: everything up to the end of D (IST) is in, 18:31 UTC is not
    only_to = {r["id"] for r in items(client.get(LIST, params={"to": "2026-03-10"}))}
    assert str(last) in only_to and str(after) not in only_to


def test_from_after_to_is_422_bad_range(desk: Make) -> None:
    _, client = desk("admin")
    response = client.get(LIST, params={"from": "2026-03-11", "to": "2026-03-10"})
    assert response.status_code == 422
    assert response.json()["code"] == "bad_range"
    assert export(client, date(2026, 3, 11), date(2026, 3, 10)).status_code == 422


# ---- privacy ----------------------------------------------------------------------------

LEAKS = ["Zed Quillfeather", "zqx.leak@private-leak.example", "9876500011", "Refund for my order"]


def seed_leaky(owner: Engine, tenant: UUID) -> None:
    detail = {
        "mode": "auto_send",
        "customer_ref": "cust-9",
        "subject": LEAKS[3],
        "from_addr": LEAKS[1],
        "body": f"Hello, call {LEAKS[2]}",
        "name": LEAKS[0],
        "reason": LEAKS[3],
    }
    add_event(owner, tenant, when=at(D), trace_id="trace-leak", detail=detail)
    add_event(
        owner,
        tenant,
        when=at(D, 10),
        action="review.approved",
        actor_kind="user",
        actor_user_id=user_id(owner, tenant),
        detail=detail,
    )


def test_list_and_export_never_carry_subject_body_address_name_or_phone(
    desk: Make, owner_engine: Engine
) -> None:
    person, client = desk("admin")
    seed_leaky(owner_engine, person.tenant_id)
    listing = client.get(LIST, params={"from": "2026-03-10", "to": "2026-03-10"})
    file = export(client)
    assert listing.status_code == 200 and file.status_code == 200
    for leak in [*LEAKS, "Test Person"]:  # "Test Person" is the signed-in staff member's name
        assert leak not in listing.text, leak
        assert leak not in file.text, leak
    assert "Test Person" not in " ".join(r["result_text"] for r in items(listing))


# ---- export: columns, escaping ----------------------------------------------------------


def test_the_export_has_the_agreed_columns_headers_and_rows(
    desk: Make, owner_engine: Engine
) -> None:
    person, client = desk("supervisor")
    event = add_event(
        owner_engine,
        person.tenant_id,
        when=at(D, 9, 0),
        trace_id="trace-x1",
        subject_id="msg-1",
        detail={
            "mode": "auto_send",
            "channel": "email",
            "customer_ref": "cust-5",
            "topic": "billing",
            "manifest_id": "man-7",
            "policy_version": "pol-3",
        },
    )
    add_event(  # a non-decision action is in the file (full ledger), with blank derived columns
        owner_engine, person.tenant_id, when=at(D, 8), action="customer.linked", subject_id="msg-2"
    )
    response = export(client)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    assert "utf-8" in response.headers["content-type"].lower()
    assert response.headers["content-disposition"] == (
        'attachment; filename="audit-2026-03-10-2026-03-10.csv"'
    )
    assert response.headers["cache-control"] == "no-store"
    assert response.headers.get("X-Trace-Id")
    header, rows = parse_csv(response.text)
    assert header == HEADER
    assert len(rows) == 2
    newest = rows[0]  # same order as the list: newest first
    assert newest["event_id"] == str(event)
    assert "2026-03-10" in newest["time_utc"] and "09:00" in newest["time_utc"]
    assert "2026-03-10" in newest["time_ist"] and "14:30" in newest["time_ist"]
    assert newest["channel"] == "email" and newest["customer_ref"] == "cust-5"
    assert newest["topic"] == "billing" and newest["result"] == "ok"
    assert newest["actor_kind"] == "system" and newest["subject_type"] == "inbound_message"
    assert newest["subject_id"] == "msg-1" and newest["trace_id"] == "trace-x1"
    assert newest["manifest_id"] == "man-7" and newest["policy_version"] == "pol-3"
    older = rows[1]
    assert older["customer_ref"] == "" and older["topic"] == "" and older["manifest_id"] == ""
    assert older["trace_id"] == ""


def test_the_export_applies_the_same_filters_as_the_list(desk: Make, owner_engine: Engine) -> None:
    person, client = desk("admin")
    t = person.tenant_id
    add_event(owner_engine, t, when=at(D, 1), subject_type="inbound_message", trace_id="t-e")
    add_event(owner_engine, t, when=at(D, 2), subject_type="conversation", trace_id="t-c")
    _, rows = parse_csv(export(client, channel="chat").text)
    assert [r["trace_id"] for r in rows] == ["t-c"]
    _, rows = parse_csv(export(client, q="t-e").text)
    assert [r["trace_id"] for r in rows] == ["t-e"]


@pytest.mark.parametrize("prefix", ["=", "+", "-", "@", "\t", "\r"])
def test_cells_that_could_run_as_formulas_get_a_leading_apostrophe(
    desk: Make, owner_engine: Engine, prefix: str
) -> None:
    person, client = desk("admin")
    value = f"{prefix}SUM(1)"
    add_event(
        owner_engine,
        person.tenant_id,
        when=at(D),
        subject_id=value,
        detail={"mode": "auto_send", "customer_ref": value, "topic": value},
    )
    _, rows = parse_csv(export(client).text)
    (row,) = rows
    for column in ("subject_id", "customer_ref", "topic"):
        assert row[column] == "'" + value, column


def test_commas_and_quotes_are_quoted_so_the_row_stays_whole(
    desk: Make, owner_engine: Engine
) -> None:
    person, client = desk("admin")
    tricky = 'a,"b", c'
    add_event(owner_engine, person.tenant_id, when=at(D), subject_id=tricky)
    header, rows = parse_csv(export(client).text)
    assert len(rows) == 1 and rows[0]["subject_id"] == tricky and len(header) == len(HEADER)


# ---- export: range and size limits ------------------------------------------------------


def test_the_export_needs_both_from_and_to(desk: Make, owner_engine: Engine) -> None:
    person, client = desk("admin")
    for response in (export(client, D, None), export(client, None, D), export(client, None, None)):
        assert response.status_code == 422, response.text
    assert exported_rows(owner_engine, person.tenant_id) == []


def test_a_32_day_range_is_422_range_too_long_and_31_days_is_allowed(
    desk: Make, owner_engine: Engine
) -> None:
    person, client = desk("admin")
    too_long = export(client, date(2026, 3, 1), date(2026, 4, 1))
    assert too_long.status_code == 422
    assert too_long.json()["code"] == "range_too_long"
    assert exported_rows(owner_engine, person.tenant_id) == []
    assert export(client, date(2026, 3, 1), date(2026, 3, 31)).status_code == 200
    assert len(exported_rows(owner_engine, person.tenant_id)) == 1


def test_more_rows_than_the_cap_is_422_too_many_rows_and_writes_no_audit_row(
    desk: Make, owner_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(service, "MAX_ROWS", 3)
    person, client = desk("admin")
    add_many(owner_engine, person.tenant_id, 4, at(D))
    response = export(client)
    assert response.status_code == 422, response.text
    assert response.json()["code"] == "too_many_rows"
    assert exported_rows(owner_engine, person.tenant_id) == []


def test_exactly_the_cap_is_allowed(
    desk: Make, owner_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(service, "MAX_ROWS", 3)
    person, client = desk("admin")
    add_many(owner_engine, person.tenant_id, 3, at(D))
    response = export(client)
    assert response.status_code == 200
    assert len(parse_csv(response.text)[1]) == 3


def test_the_documented_limits_are_31_days_and_100000_rows() -> None:
    assert service.MAX_DAYS == 31
    assert service.MAX_ROWS == 100_000


# ---- export is itself audited -----------------------------------------------------------


def test_a_good_export_writes_one_audit_row_that_matches_the_file(
    desk: Make, owner_engine: Engine
) -> None:
    person, client = desk("supervisor")
    add_many(owner_engine, person.tenant_id, 5, at(D))
    typed_text = "typed-by-a-person-xyz"
    response = export(client, channel="email", q=typed_text)
    assert response.status_code == 200
    assert parse_csv(response.text)[1] == []  # q matches nothing: still audited
    (row,) = exported_rows(owner_engine, person.tenant_id)
    assert row.actor_kind == "user" and row.actor_user_id == user_id(owner_engine, person.tenant_id)
    assert row.result == "ok" and row.subject_type == "audit_export"
    trace = response.headers["X-Trace-Id"]
    assert row.trace_id == trace and row.subject_id == trace
    d = row.detail
    assert d["from"] == "2026-03-10" and d["to"] == "2026-03-10"
    assert d["channel"] == "email" and d["q_used"] is True and d["row_count"] == 0
    assert isinstance(d["max_event_id"], int)
    assert typed_text not in all_audit_text(owner_engine, person.tenant_id)


def test_row_count_equals_the_data_lines_and_q_used_is_false_when_unused(
    desk: Make, owner_engine: Engine
) -> None:
    person, client = desk("admin")
    add_many(owner_engine, person.tenant_id, 5, at(D))
    response = export(client)
    assert len(parse_csv(response.text)[1]) == 5
    (row,) = exported_rows(owner_engine, person.tenant_id)
    assert row.detail["row_count"] == 5 and row.detail["q_used"] is False
    assert row.detail["channel"] is None and row.detail["result"] is None


def test_the_export_row_is_not_inside_its_own_file(desk: Make, owner_engine: Engine) -> None:
    person, client = desk("admin")
    today = ist_today()
    first = export(client, today - timedelta(days=1), today)  # holds the sign-in rows
    assert first.status_code == 200
    (row,) = exported_rows(owner_engine, person.tenant_id)
    lines = parse_csv(first.text)[1]
    assert "audit_export" not in first.text
    assert len(lines) == row.detail["row_count"]
    assert all(int(r["event_id"]) <= row.detail["max_event_id"] for r in lines)
    # the second download does show the first one's row, and is audited itself
    second = export(client, today - timedelta(days=1), today)
    assert str(row.id) in {r["event_id"] for r in parse_csv(second.text)[1]}
    assert len(exported_rows(owner_engine, person.tenant_id)) == 2


def test_two_exports_write_two_rows_and_a_list_call_writes_none(
    desk: Make, owner_engine: Engine
) -> None:
    person, client = desk("admin")
    client.get(LIST)
    client.get(LIST, params={"q": "x"})
    assert exported_rows(owner_engine, person.tenant_id) == []
    export(client)
    export(client)
    assert len(exported_rows(owner_engine, person.tenant_id)) == 2


@pytest.mark.parametrize(
    "start,end",
    [(date(2026, 3, 11), date(2026, 3, 10)), (date(2026, 3, 1), date(2026, 4, 1))],
)
def test_a_refused_export_writes_no_audit_row(
    desk: Make, owner_engine: Engine, start: date, end: date
) -> None:
    person, client = desk("admin")
    assert export(client, start, end).status_code == 422
    assert exported_rows(owner_engine, person.tenant_id) == []


# ---- streaming and logs -----------------------------------------------------------------


def test_stream_csv_yields_the_header_before_reading_every_row(
    desk: Make, owner_engine: Engine, app_engine: Engine
) -> None:
    person, _ = desk("admin")
    add_many(owner_engine, person.tenant_id, 5000, at(D))
    with owner_engine.connect() as c:
        max_id = c.execute(
            text("select max(id) from audit_events where tenant_id = :t"), {"t": person.tenant_id}
        ).scalar_one()
    start, end = service.ist_range(D, D)
    filters = service.Filters(
        channel=None, result=None, start_utc=start, end_utc=end or start, q=None
    )
    stream = service.stream_csv(app_engine, person.tenant_id, filters, max_id)
    first = next(iter(stream))
    assert "event_id" in first and "bulk-" not in first  # header alone, rows not read yet
    rest = "".join(stream)
    assert rest.count("\n") >= 5000 - 1


def test_list_and_export_log_only_ids_and_counts(
    desk: Make, owner_engine: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    person, client = desk("admin")
    seed_leaky(owner_engine, person.tenant_id)
    with caplog.at_level(logging.DEBUG):
        client.get(LIST, params={"from": "2026-03-10", "to": "2026-03-10", "q": "trace-leak"})
        export(client)
    for leak in LEAKS:
        assert leak not in caplog.text, leak
