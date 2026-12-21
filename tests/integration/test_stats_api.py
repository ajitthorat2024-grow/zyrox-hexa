# ruff: noqa: F811  (pytest fixtures are imported and then requested by name)
"""PR D2 (.claude/reports/real-stubs-cheap-plan.md): /stats/overview, /hourly, /outcomes are real.

Spec: docs/03-api-contract.md L33-35 and the plan's D2 section. Defaults taken (decisions on the
plan's open questions): blocked = every spam verdict not released (automated mail included);
emails_received = everything ingested; 7d and 30d are rolling IST days including today, with the
delta against the previous equal window; chats and "answered by AI" are 0 until M5.
- overview keys are exactly {emails_received, emails_delta_pct, chats_answered,
  chat_first_words_ms_avg, ai_answered_pct, waiting_for_approval}.
- hourly is {hours:[{hour, messages}]}, 24 entries, hours 0..23 in IST, default date today (IST).
  A date more than 400 days from today is 422; a near future date is all zeros.
- outcomes keys are exactly {ai_answered, sent_to_person, blocked}.
- Any signed-in role may read (the contract marks no role); signed out is 401.
- A bad range or date is 422 (never 5xx). Reads write nothing. No mail text in logs or responses.
"""

import logging
from collections.abc import Callable, Iterator
from datetime import UTC, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from apps.api.main import app
from tests.integration.conftest import make_person  # noqa: F401  (fixture)
from tests.integration.customer_helpers import purge
from tests.integration.helpers import API, Person, sign_in_fully
from tests.integration.review_helpers import add_review_item
from tests.integration.stats_helpers import (
    MARK_FROM,
    MARK_SUBJECT,
    add_classification,
    add_mail,
    add_verdict,
    ist_at,
    ist_midnight,
)

OVERVIEW_KEYS = {
    "emails_received",
    "emails_delta_pct",
    "chats_answered",
    "chat_first_words_ms_avg",
    "ai_answered_pct",
    "waiting_for_approval",
}
OUTCOME_KEYS = {"ai_answered", "sent_to_person", "blocked"}


@pytest.fixture
def desk(
    make_person: Callable[..., Person], owner_engine: Engine
) -> Iterator[tuple[Person, TestClient]]:
    person = make_person(role="admin")
    client = TestClient(app)
    sign_in_fully(client, person)
    try:
        yield person, client
    finally:
        purge(owner_engine, [person.tenant_id])


def overview(client: TestClient, range_: str = "today") -> dict[str, object]:
    response = client.get(f"{API}/stats/overview", params={"range": range_})
    assert response.status_code == 200, response.text
    return response.json()  # type: ignore[no-any-return]


def outcomes(client: TestClient, range_: str = "today") -> dict[str, int]:
    response = client.get(f"{API}/stats/outcomes", params={"range": range_})
    assert response.status_code == 200, response.text
    return response.json()  # type: ignore[no-any-return]


def hourly(client: TestClient, date: str | None = None) -> dict[str, list[dict[str, int]]]:
    response = client.get(f"{API}/stats/hourly", params={"date": date} if date else None)
    assert response.status_code == 200, response.text
    return response.json()  # type: ignore[no-any-return]


def by_hour(body: dict[str, list[dict[str, int]]]) -> dict[int, int]:
    return {h["hour"]: h["messages"] for h in body["hours"]}


# --- overview ---------------------------------------------------------------


def test_overview_has_exactly_the_contract_keys(desk: tuple[Person, TestClient]) -> None:
    _, client = desk
    body = overview(client)
    assert set(body) == OVERVIEW_KEYS
    assert isinstance(body["emails_received"], int)
    assert isinstance(body["emails_delta_pct"], int | float)


def test_an_empty_tenant_gets_zeros_not_errors(desk: tuple[Person, TestClient]) -> None:
    _, client = desk
    assert overview(client) == {k: 0 for k in OVERVIEW_KEYS}
    assert outcomes(client) == {"ai_answered": 0, "sent_to_person": 0, "blocked": 0}


def test_today_counts_from_ist_midnight_not_the_evening_before(
    desk: tuple[Person, TestClient], owner_engine: Engine
) -> None:
    person, client = desk
    add_mail(owner_engine, person.tenant_id, ist_midnight() - timedelta(hours=1))  # 23:00 IST yday
    add_mail(owner_engine, person.tenant_id, ist_midnight() + timedelta(minutes=30))  # 00:30 IST
    assert overview(client, "today")["emails_received"] == 1


def test_the_utc_date_does_not_decide_the_day(
    desk: tuple[Person, TestClient], owner_engine: Engine
) -> None:
    """23:00 IST yesterday and 00:30 IST today share one UTC date; only the IST day counts."""
    person, client = desk
    before = ist_midnight() - timedelta(hours=1)
    after = ist_midnight() + timedelta(minutes=30)
    assert before.astimezone(UTC).date() == after.astimezone(UTC).date()
    add_mail(owner_engine, person.tenant_id, before)
    add_mail(owner_engine, person.tenant_id, after)
    assert overview(client, "today")["emails_received"] == 1


def test_seven_days_includes_yesterday_evening_and_today(
    desk: tuple[Person, TestClient], owner_engine: Engine
) -> None:
    person, client = desk
    add_mail(owner_engine, person.tenant_id, ist_at(-1, 23))
    add_mail(owner_engine, person.tenant_id, ist_at(0, 0, 30))
    add_mail(owner_engine, person.tenant_id, ist_at(-6, 1))  # first IST day of the 7-day window
    add_mail(owner_engine, person.tenant_id, ist_at(-7, 23))  # one day too old
    assert overview(client, "7d")["emails_received"] == 3


def test_thirty_days_is_a_rolling_window_of_thirty_ist_days(
    desk: tuple[Person, TestClient], owner_engine: Engine
) -> None:
    person, client = desk
    add_mail(owner_engine, person.tenant_id, ist_at(-29, 1))  # in
    add_mail(owner_engine, person.tenant_id, ist_at(-30, 23))  # out
    add_mail(owner_engine, person.tenant_id, ist_at(0, 0, 30))  # in
    assert overview(client, "30d")["emails_received"] == 2


def test_emails_received_includes_spam_and_automated_mail(
    desk: tuple[Person, TestClient], owner_engine: Engine
) -> None:
    person, client = desk
    spam = add_mail(owner_engine, person.tenant_id, ist_at(0, 0, 30))
    auto = add_mail(owner_engine, person.tenant_id, ist_at(0, 0, 40))
    add_mail(owner_engine, person.tenant_id, ist_at(0, 0, 50))
    add_verdict(owner_engine, person.tenant_id, spam, reason="spam")
    add_verdict(owner_engine, person.tenant_id, auto, reason="newsletter")
    assert overview(client)["emails_received"] == 3


def test_today_delta_compares_with_the_whole_previous_ist_day(
    desk: tuple[Person, TestClient], owner_engine: Engine
) -> None:
    person, client = desk
    add_mail(owner_engine, person.tenant_id, ist_at(0, 0, 30))  # today: 1
    add_mail(owner_engine, person.tenant_id, ist_at(-1, 23))  # yesterday: 2
    add_mail(owner_engine, person.tenant_id, ist_at(-1, 12))
    assert overview(client, "today")["emails_delta_pct"] == -50.0


def test_seven_day_delta_compares_with_the_previous_seven_days(
    desk: tuple[Person, TestClient], owner_engine: Engine
) -> None:
    person, client = desk
    add_mail(owner_engine, person.tenant_id, ist_at(-1, 23))  # current: 2
    add_mail(owner_engine, person.tenant_id, ist_at(0, 0, 30))
    add_mail(owner_engine, person.tenant_id, ist_at(-7, 1))  # previous: 1 (day -7 is first of it)
    assert overview(client, "7d")["emails_delta_pct"] == 100.0


def test_thirty_day_delta_compares_with_the_previous_thirty_days(
    desk: tuple[Person, TestClient], owner_engine: Engine
) -> None:
    person, client = desk
    add_mail(owner_engine, person.tenant_id, ist_at(-29, 1))
    add_mail(owner_engine, person.tenant_id, ist_at(0, 0, 30))
    add_mail(owner_engine, person.tenant_id, ist_at(-30, 1))  # previous window: 1
    body = overview(client, "30d")
    assert body["emails_received"] == 2
    assert body["emails_delta_pct"] == 100.0


def test_a_previous_window_of_zero_gives_a_delta_of_zero_not_an_error(
    desk: tuple[Person, TestClient], owner_engine: Engine
) -> None:
    person, client = desk
    add_mail(owner_engine, person.tenant_id, ist_at(0, 0, 30))
    body = overview(client, "today")
    assert body["emails_received"] == 1
    assert body["emails_delta_pct"] == 0.0


def test_chat_numbers_and_ai_answered_are_zero_until_replies_are_sent(
    desk: tuple[Person, TestClient], owner_engine: Engine
) -> None:
    person, client = desk
    mail = add_mail(owner_engine, person.tenant_id, ist_at(0, 0, 30))
    add_classification(owner_engine, person.tenant_id, mail, needs_person=False)
    body = overview(client)
    assert body["chats_answered"] == 0
    assert body["chat_first_words_ms_avg"] == 0
    assert body["ai_answered_pct"] == 0.0
    assert outcomes(client)["ai_answered"] == 0


def test_waiting_for_approval_equals_the_pending_review_count(
    desk: tuple[Person, TestClient], owner_engine: Engine
) -> None:
    person, client = desk
    for minute in (10, 20):
        mail = add_mail(owner_engine, person.tenant_id, ist_at(0, 0, minute))
        add_review_item(owner_engine, person.tenant_id, mail)
    live = client.get(f"{API}/review-items/count").json()["pending"]
    assert live == 2
    assert overview(client)["waiting_for_approval"] == live


# --- hourly -----------------------------------------------------------------


def test_hourly_is_24_ist_hours_in_order_zero_filled(desk: tuple[Person, TestClient]) -> None:
    _, client = desk
    body = hourly(client)
    assert set(body) == {"hours"}
    assert [h["hour"] for h in body["hours"]] == list(range(24))
    assert all(set(h) == {"hour", "messages"} for h in body["hours"])
    assert all(h["messages"] == 0 for h in body["hours"])


def test_half_past_midnight_and_half_past_eleven_ist_land_in_hours_0_and_23(
    desk: tuple[Person, TestClient], owner_engine: Engine
) -> None:
    person, client = desk
    add_mail(owner_engine, person.tenant_id, ist_at(0, 0, 30))
    add_mail(owner_engine, person.tenant_id, ist_at(0, 23, 30))
    today = ist_midnight().date().isoformat()
    counts = by_hour(hourly(client, today))
    assert (counts[0], counts[23]) == (1, 1)
    assert sum(counts.values()) == 2
    assert len(counts) == 24


def test_hourly_defaults_to_today_in_ist(
    desk: tuple[Person, TestClient], owner_engine: Engine
) -> None:
    person, client = desk
    add_mail(owner_engine, person.tenant_id, ist_at(0, 0, 30))
    add_mail(owner_engine, person.tenant_id, ist_at(-1, 23, 30))  # yesterday: not counted
    assert by_hour(hourly(client)) == by_hour(hourly(client, ist_midnight().date().isoformat()))
    assert sum(by_hour(hourly(client)).values()) == 1


def test_hourly_for_yesterday_counts_only_yesterday(
    desk: tuple[Person, TestClient], owner_engine: Engine
) -> None:
    person, client = desk
    add_mail(owner_engine, person.tenant_id, ist_at(-1, 23, 30))
    add_mail(owner_engine, person.tenant_id, ist_at(0, 0, 30))
    yesterday = (ist_midnight() - timedelta(days=1)).date().isoformat()
    counts = by_hour(hourly(client, yesterday))
    assert counts[23] == 1
    assert sum(counts.values()) == 1


def test_a_near_future_date_is_all_zeros(desk: tuple[Person, TestClient]) -> None:
    _, client = desk
    tomorrow = (ist_midnight() + timedelta(days=2)).date().isoformat()
    body = hourly(client, tomorrow)
    assert len(body["hours"]) == 24
    assert sum(by_hour(body).values()) == 0


@pytest.mark.parametrize("days", [-500, 500])
def test_a_date_far_from_today_is_422(desk: tuple[Person, TestClient], days: int) -> None:
    _, client = desk
    far = (ist_midnight() + timedelta(days=days)).date().isoformat()
    assert client.get(f"{API}/stats/hourly", params={"date": far}).status_code == 422


@pytest.mark.parametrize("bad", ["not-a-date", "2026-13-40", "20260101", ""])
def test_a_bad_date_is_422(desk: tuple[Person, TestClient], bad: str) -> None:
    _, client = desk
    assert client.get(f"{API}/stats/hourly", params={"date": bad}).status_code == 422


# --- outcomes ---------------------------------------------------------------


def test_outcomes_has_exactly_the_contract_keys(desk: tuple[Person, TestClient]) -> None:
    _, client = desk
    assert set(outcomes(client)) == OUTCOME_KEYS


def test_a_classification_that_needs_a_person_counts_as_sent_to_a_person(
    desk: tuple[Person, TestClient], owner_engine: Engine
) -> None:
    person, client = desk
    for needs in (True, True, False):
        mail = add_mail(owner_engine, person.tenant_id, ist_at(0, 0, 30))
        add_classification(owner_engine, person.tenant_id, mail, needs_person=needs)
    assert outcomes(client)["sent_to_person"] == 2


def test_blocked_counts_every_unreleased_verdict_including_automated_mail(
    desk: tuple[Person, TestClient], owner_engine: Engine
) -> None:
    person, client = desk
    for reason in ("spam", "phishing", "virus", "auto_reply", "bounce", "newsletter"):
        mail = add_mail(owner_engine, person.tenant_id, ist_at(0, 0, 30))
        add_verdict(owner_engine, person.tenant_id, mail, reason=reason)
    assert outcomes(client)["blocked"] == 6


def test_a_released_verdict_is_not_blocked_any_more(
    desk: tuple[Person, TestClient], owner_engine: Engine
) -> None:
    person, client = desk
    kept = add_mail(owner_engine, person.tenant_id, ist_at(0, 0, 30))
    freed = add_mail(owner_engine, person.tenant_id, ist_at(0, 0, 40))
    add_verdict(owner_engine, person.tenant_id, kept)
    add_verdict(owner_engine, person.tenant_id, freed, released=True)
    assert outcomes(client)["blocked"] == 1


def test_outcomes_follow_the_ist_window(
    desk: tuple[Person, TestClient], owner_engine: Engine
) -> None:
    person, client = desk
    old = add_mail(owner_engine, person.tenant_id, ist_at(-1, 23))
    new = add_mail(owner_engine, person.tenant_id, ist_at(0, 0, 30))
    add_verdict(owner_engine, person.tenant_id, old, when=ist_at(-1, 23))
    add_verdict(owner_engine, person.tenant_id, new, when=ist_at(0, 0, 30))
    add_classification(owner_engine, person.tenant_id, old, needs_person=True, when=ist_at(-1, 23))
    add_classification(
        owner_engine, person.tenant_id, new, needs_person=True, when=ist_at(0, 0, 30)
    )
    today = outcomes(client, "today")
    week = outcomes(client, "7d")
    assert (today["blocked"], today["sent_to_person"]) == (1, 1)
    assert (week["blocked"], week["sent_to_person"]) == (2, 2)


# --- access, input, safety --------------------------------------------------


@pytest.mark.parametrize("path", ["overview", "hourly", "outcomes"])
def test_signed_out_is_401(path: str) -> None:
    assert TestClient(app).get(f"{API}/stats/{path}").status_code == 401


@pytest.mark.parametrize("role", ["admin", "supervisor", "agent", "reviewer", "ml_lead"])
def test_any_signed_in_role_can_read_all_three(
    make_person: Callable[..., Person], owner_engine: Engine, role: str
) -> None:
    person = make_person(role=role)
    try:
        client = TestClient(app)
        sign_in_fully(client, person)
        for path in ("overview", "hourly", "outcomes"):
            assert client.get(f"{API}/stats/{path}").status_code == 200, (role, path)
    finally:
        purge(owner_engine, [person.tenant_id])


@pytest.mark.parametrize("path", ["overview", "outcomes"])
@pytest.mark.parametrize("bad", ["90d", "week", "", "TODAY"])
def test_a_bad_range_is_422_never_a_server_error(
    desk: tuple[Person, TestClient], path: str, bad: str
) -> None:
    _, client = desk
    assert client.get(f"{API}/stats/{path}", params={"range": bad}).status_code == 422


@pytest.mark.parametrize("path", ["overview", "outcomes"])
def test_the_range_defaults_to_today_when_left_out(
    desk: tuple[Person, TestClient], owner_engine: Engine, path: str
) -> None:
    person, client = desk
    add_mail(owner_engine, person.tenant_id, ist_at(-1, 23))
    response = client.get(f"{API}/stats/{path}")
    assert response.status_code == 200
    if path == "overview":
        assert response.json()["emails_received"] == 0


def test_reads_are_idempotent_and_write_nothing(
    desk: tuple[Person, TestClient], owner_engine: Engine
) -> None:
    person, client = desk
    mail = add_mail(owner_engine, person.tenant_id, ist_at(0, 0, 30))
    add_verdict(owner_engine, person.tenant_id, mail)

    def snapshot() -> tuple[object, ...]:
        with owner_engine.connect() as c:
            counts = [
                c.execute(
                    text(f"select count(*) from {t} where tenant_id = :t"),  # noqa: S608
                    {"t": person.tenant_id},
                ).scalar_one()
                for t in ("audit_events", "jobs", "inbound_messages", "spam_verdicts")
            ]
        return (
            tuple(counts),
            overview(client),
            overview(client, "7d"),
            hourly(client),
            outcomes(client),
        )

    first = snapshot()
    audit_after_first = first[0]
    second = snapshot()
    assert first[1:] == second[1:]
    assert audit_after_first == second[0]


def test_no_mail_text_reaches_the_logs_or_the_responses(
    desk: tuple[Person, TestClient],
    owner_engine: Engine,
    caplog: pytest.LogCaptureFixture,
) -> None:
    person, client = desk
    mail = add_mail(
        owner_engine,
        person.tenant_id,
        ist_at(0, 0, 30),
        subject=MARK_SUBJECT,
        from_addr=MARK_FROM,
    )
    add_verdict(owner_engine, person.tenant_id, mail)
    add_classification(owner_engine, person.tenant_id, mail, needs_person=True)
    seen = []
    with caplog.at_level(logging.DEBUG):
        for path, params in (
            ("overview", {"range": "7d"}),
            ("hourly", {}),
            ("outcomes", {"range": "30d"}),
        ):
            seen.append(client.get(f"{API}/stats/{path}", params=params).text)
    everything = caplog.text + "".join(seen)
    assert MARK_SUBJECT not in everything
    assert MARK_FROM not in everything


def test_the_ai_health_route_is_real_and_no_longer_a_501_stub(
    desk: tuple[Person, TestClient],
) -> None:
    """PR 4 built /aiops/health (admin only; unmeasured fields are null); signed out is 401."""
    _, client = desk
    assert client.get(f"{API}/aiops/health").status_code == 200
    assert TestClient(app).get(f"{API}/aiops/health").status_code == 401
