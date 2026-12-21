# ruff: noqa: F811  (pytest fixtures are imported and then requested by name)
"""PR-C (.claude/reports/realmode-bugs-plan.md): `GET /api/v1/review-items` and `/count` are real.

Interface assumed (from the plan and docs/03-api-contract.md; the coder must match, or tell QA):
- `GET /api/v1/review-items?status=pending&cursor=&limit=` -> `{items: [ReviewItem], next_cursor}`;
  each item is exactly `{id, customer_name, channel, subject, reason_code, reason_text, age_s,
  version}` (the existing `ReviewItem` schema). Channel is "email".
- Order is newest first (`created_at desc, id desc`); cursor is opaque, encodes `created_at|id`.
- `status` defaults to `pending`; one of pending/approved/rejected/expired, anything else is a 4xx
  `Problem` (422 per the plan), never a 5xx.
- `limit` follows the Inbox rule: clamped to 1..100 (default 50). A bad `cursor` is 400
  `bad_cursor` (same as the Inbox).
- `customer_name` is the mail's `from_name`, falling back to `from_addr` when there is no name.
- `age_s` is whole seconds since `created_at`.
- Any signed-in role may read the list and the count (contract marks no role on the GET rows).
- Privacy assumption: the contract lists `subject` and `customer_name` for this list, so those two
  (mail text the Inbox already shows) are allowed. Body text, draft text, `from_addr` when a name
  exists, message ids and trace ids are not in the list response.
- `/review-items/count` is the live number of pending rows of the tenant.
- approve / reject / assign stay 501 (read-only queue until M5 sends).
Invented people and reserved domains only.
"""

from collections.abc import Callable, Iterator
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from apps.api.main import app
from tests.integration.conftest import make_person  # noqa: F401  (fixture)
from tests.integration.customer_helpers import purge
from tests.integration.fast_helpers import add_account, add_message
from tests.integration.helpers import API, Person, sign_in_fully
from tests.integration.review_helpers import add_draft, add_review_item

URL = f"{API}/review-items"
ITEM_KEYS = {
    "id",
    "customer_name",
    "channel",
    "subject",
    "reason_code",
    "reason_text",
    "age_s",
    "version",
}
BODY_MARK = "BODYTEXT-ZQX-must-not-leak"
DRAFT_MARK = "DRAFTTEXT-ZQX"


@pytest.fixture
def desks(
    make_person: Callable[..., Person], owner_engine: Engine
) -> Iterator[tuple[Person, Person]]:
    one, two = make_person(role="admin"), make_person(role="admin")
    try:
        yield one, two
    finally:
        purge(owner_engine, [one.tenant_id, two.tenant_id])


def mail(
    owner: Engine,
    person: Person,
    *,
    subject: str = "Invented subject",
    name: str | None = "Asha Invented",
    address: str = "asha@example.test",
    account: UUID | None = None,
) -> UUID:
    acct = account or add_account(owner, person.tenant_id)
    message = add_message(owner, person.tenant_id, acct)
    with owner.begin() as c:
        c.execute(
            text(
                "update inbound_messages set subject = :s, from_name = :n, from_addr = :a"
                " where id = :m"
            ),
            {"s": subject, "n": name, "a": address, "m": message},
        )
    return message


def item(
    owner: Engine,
    person: Person,
    *,
    created: str | None = None,
    status: str = "pending",
    **mail_args: object,
) -> UUID:
    message = mail(owner, person, **mail_args)  # type: ignore[arg-type]
    review = add_review_item(owner, person.tenant_id, message)
    with owner.begin() as c:
        c.execute(
            text(
                "update review_items set status = :s,"
                " created_at = coalesce(cast(:c as timestamptz), created_at) where id = :i"
            ),
            {"s": status, "c": created, "i": review},
        )
    return review


def signed_in(person: Person) -> TestClient:
    client = TestClient(app)
    sign_in_fully(client, person)
    return client


def ids(response_json: dict[str, object]) -> list[str]:
    return [i["id"] for i in response_json["items"]]  # type: ignore[attr-defined]


# ---- 1. what the list returns -----------------------------------------------------------------


def test_a_pending_item_is_listed_in_the_contract_shape(
    owner_engine: Engine, desks: tuple[Person, Person]
) -> None:
    one, _ = desks
    review = item(owner_engine, one, subject="Where is my refund", name="Asha Invented")
    out = signed_in(one).get(URL)
    assert out.status_code == 200, out.text
    (row,) = out.json()["items"]
    assert set(row) == ITEM_KEYS
    assert row["id"] == str(review)
    assert (row["customer_name"], row["channel"], row["subject"]) == (
        "Asha Invented",
        "email",
        "Where is my refund",
    )
    assert row["reason_code"] == "refund_overdue"
    assert row["reason_text"] == "The refund date has passed, so a person checks it."
    assert row["version"] == 1
    assert isinstance(row["age_s"], int)
    assert out.json()["next_cursor"] is None


def test_without_a_name_the_customer_is_shown_by_address(
    owner_engine: Engine, desks: tuple[Person, Person]
) -> None:
    one, _ = desks
    item(owner_engine, one, name=None, address="nameless@example.test")
    (row,) = signed_in(one).get(URL).json()["items"]
    assert row["customer_name"] == "nameless@example.test"


def test_age_is_the_seconds_since_the_item_was_created(
    owner_engine: Engine, desks: tuple[Person, Person]
) -> None:
    one, _ = desks
    item(owner_engine, one)
    with owner_engine.begin() as c:
        c.execute(
            text(
                "update review_items set created_at = now() - interval '2 hours'"
                " where tenant_id = :t"
            ),
            {"t": one.tenant_id},
        )
    (row,) = signed_in(one).get(URL).json()["items"]
    assert 7200 <= row["age_s"] <= 7260


def test_pending_items_are_listed_newest_first(
    owner_engine: Engine, desks: tuple[Person, Person]
) -> None:
    one, _ = desks
    old = item(owner_engine, one, created="2026-12-01T10:00:00Z")
    new = item(owner_engine, one, created="2026-12-03T10:00:00Z")
    mid = item(owner_engine, one, created="2026-12-02T10:00:00Z")
    assert ids(signed_in(one).get(URL).json()) == [str(new), str(mid), str(old)]


def test_decided_and_expired_items_are_not_listed_by_default(
    owner_engine: Engine, desks: tuple[Person, Person]
) -> None:
    one, _ = desks
    waiting = item(owner_engine, one)
    for state in ("approved", "rejected", "expired"):
        item(owner_engine, one, status=state)
    client = signed_in(one)
    assert ids(client.get(URL).json()) == [str(waiting)]
    assert ids(client.get(URL, params={"status": "pending"}).json()) == [str(waiting)]


def test_the_status_filter_returns_only_that_status(
    owner_engine: Engine, desks: tuple[Person, Person]
) -> None:
    one, _ = desks
    item(owner_engine, one)
    done = item(owner_engine, one, status="approved")
    gone = item(owner_engine, one, status="rejected")
    client = signed_in(one)
    assert ids(client.get(URL, params={"status": "approved"}).json()) == [str(done)]
    assert ids(client.get(URL, params={"status": "rejected"}).json()) == [str(gone)]


def test_an_unknown_status_is_refused_with_a_problem(
    owner_engine: Engine, desks: tuple[Person, Person]
) -> None:
    one, _ = desks
    item(owner_engine, one)
    out = signed_in(one).get(URL, params={"status": "bogus"})
    assert out.status_code == 422
    assert 400 <= out.status_code < 500


def test_an_empty_queue_is_an_empty_list_not_an_error(desks: tuple[Person, Person]) -> None:
    one, _ = desks
    out = signed_in(one).get(URL)
    assert (out.status_code, out.json()) == (200, {"items": [], "next_cursor": None})


# ---- 2. paging ---------------------------------------------------------------------------------


def test_pages_do_not_overlap_and_together_cover_every_item(
    owner_engine: Engine, desks: tuple[Person, Person]
) -> None:
    one, _ = desks
    made = [item(owner_engine, one, created=f"2026-12-0{n}T10:00:00Z") for n in range(1, 8)]
    client = signed_in(one)
    seen: list[str] = []
    cursor: str | None = None
    for _ in range(10):
        params: dict[str, object] = {"limit": 3}
        if cursor:
            params["cursor"] = cursor
        page = client.get(URL, params=params).json()
        assert len(page["items"]) <= 3
        seen += ids(page)
        cursor = page["next_cursor"]
        if cursor is None:
            break
    assert len(seen) == len(set(seen)) == 7
    assert seen == [str(i) for i in reversed(made)]


def test_the_last_page_has_no_next_cursor_and_a_full_page_that_ends_the_list_too(
    owner_engine: Engine, desks: tuple[Person, Person]
) -> None:
    one, _ = desks
    for n in range(1, 4):
        item(owner_engine, one, created=f"2026-12-0{n}T10:00:00Z")
    out = signed_in(one).get(URL, params={"limit": 3}).json()
    assert len(out["items"]) == 3
    assert out["next_cursor"] is None


def test_paging_is_stable_when_many_items_share_one_created_at(
    owner_engine: Engine, desks: tuple[Person, Person]
) -> None:
    one, _ = desks
    for _n in range(5):
        item(owner_engine, one, created="2026-12-05T10:00:00Z")
    client = signed_in(one)
    seen: list[str] = []
    cursor: str | None = None
    for _ in range(10):
        params: dict[str, object] = {"limit": 2}
        if cursor:
            params["cursor"] = cursor
        page = client.get(URL, params=params).json()
        seen += ids(page)
        cursor = page["next_cursor"]
        if cursor is None:
            break
    assert len(seen) == len(set(seen)) == 5
    assert seen == sorted(seen, reverse=True)  # ties break on id, newest-id first


def test_the_cursor_survives_a_new_item_arriving_between_pages(
    owner_engine: Engine, desks: tuple[Person, Person]
) -> None:
    one, _ = desks
    for n in range(1, 5):
        item(owner_engine, one, created=f"2026-12-0{n}T10:00:00Z")
    client = signed_in(one)
    first = client.get(URL, params={"limit": 2}).json()
    item(owner_engine, one, created="2026-12-09T10:00:00Z")  # newer than everything
    second = client.get(URL, params={"limit": 2, "cursor": first["next_cursor"]}).json()
    assert not set(ids(first)) & set(ids(second))
    assert len(second["items"]) == 2


def test_a_garbled_cursor_is_a_clear_4xx_not_a_crash(desks: tuple[Person, Person]) -> None:
    one, _ = desks
    out = signed_in(one).get(URL, params={"cursor": "not-a-cursor!!"})
    assert out.status_code == 400
    assert out.json()["code"] == "bad_cursor"


def test_the_limit_is_kept_between_1_and_100(
    owner_engine: Engine, desks: tuple[Person, Person]
) -> None:
    one, _ = desks
    for _n in range(3):
        item(owner_engine, one)
    client = signed_in(one)
    assert len(client.get(URL, params={"limit": 1}).json()["items"]) == 1
    assert len(client.get(URL, params={"limit": 100000}).json()["items"]) == 3  # clamped, not 5xx
    zero = client.get(URL, params={"limit": 0})
    assert zero.status_code in (200, 422)
    if zero.status_code == 200:
        assert 1 <= len(zero.json()["items"]) <= 100
    assert client.get(URL, params={"limit": -5}).status_code in (200, 422)
    assert client.get(URL, params={"limit": "abc"}).status_code == 422


# ---- 3. who may read, and what the response holds ----------------------------------------------


def test_a_signed_out_caller_gets_401_on_the_list_and_the_count() -> None:
    web = TestClient(app)
    assert web.get(URL).status_code == 401
    assert web.get(f"{URL}/count").status_code == 401


@pytest.mark.parametrize("role", ["admin", "supervisor", "agent", "reviewer", "ml_lead"])
def test_any_signed_in_role_can_read_the_list_and_the_count(
    owner_engine: Engine, make_person: Callable[..., Person], role: str
) -> None:
    person = make_person(role=role)
    try:
        item(owner_engine, person)
        web = signed_in(person)
        assert web.get(URL).status_code == 200
        assert web.get(f"{URL}/count").json() == {"pending": 1}
    finally:
        purge(owner_engine, [person.tenant_id])


def test_the_list_carries_no_body_draft_address_or_trace(
    owner_engine: Engine, desks: tuple[Person, Person]
) -> None:
    one, _ = desks
    message = mail(owner_engine, one, name="Asha Invented", address="asha.secret@example.test")
    review = add_review_item(owner_engine, one.tenant_id, message)
    add_draft(owner_engine, one.tenant_id, review, message)
    with owner_engine.begin() as c:
        c.execute(
            text("update draft_replies set body_template = :b where review_item_id = :r"),
            {"b": DRAFT_MARK, "r": review},
        )
    raw = signed_in(one).get(URL).text
    for forbidden in (
        BODY_MARK,
        DRAFT_MARK,
        "asha.secret@example.test",
        str(message),
        "trace-test",
        "body_text",
        "from_email",
        "draft",
    ):
        assert forbidden not in raw


def test_reading_the_list_changes_nothing(
    owner_engine: Engine, desks: tuple[Person, Person]
) -> None:
    one, _ = desks
    item(owner_engine, one)
    tables = ("review_items", "jobs", "audit_events")
    with owner_engine.connect() as c:
        before = [
            c.execute(
                text(f"select count(*) from {t} where tenant_id = :t"),  # noqa: S608
                {"t": one.tenant_id},
            ).scalar_one()
            for t in tables
        ]
    client = signed_in(one)
    client.get(URL)
    client.get(f"{URL}/count")
    with owner_engine.connect() as c:
        after = [
            c.execute(
                text(f"select count(*) from {t} where tenant_id = :t"),  # noqa: S608
                {"t": one.tenant_id},
            ).scalar_one()
            for t in tables
        ]
    # sign-in itself writes audit rows; compare the others
    assert before[:2] == after[:2]


# ---- 4. tenant isolation -----------------------------------------------------------------------


def test_another_tenant_never_sees_these_items_in_the_list_or_the_count(
    owner_engine: Engine, desks: tuple[Person, Person]
) -> None:
    one, two = desks
    mine = item(owner_engine, one)
    theirs = item(owner_engine, two)
    web_one, web_two = signed_in(one), signed_in(two)
    assert ids(web_one.get(URL).json()) == [str(mine)]
    assert ids(web_two.get(URL).json()) == [str(theirs)]
    assert web_one.get(f"{URL}/count").json() == {"pending": 1}
    assert web_two.get(f"{URL}/count").json() == {"pending": 1}


def test_a_cursor_from_one_tenant_shows_nothing_of_another(
    owner_engine: Engine, desks: tuple[Person, Person]
) -> None:
    one, two = desks
    for n in range(1, 4):
        item(owner_engine, one, created=f"2026-12-0{n}T10:00:00Z")
    secret = item(owner_engine, two, created="2026-11-01T10:00:00Z")
    cursor = signed_in(one).get(URL, params={"limit": 1}).json()["next_cursor"]
    out = signed_in(two).get(URL, params={"cursor": cursor})
    assert out.status_code == 200
    assert ids(out.json()) == [str(secret)]  # its own item only, whatever the cursor says


# ---- 5. count ----------------------------------------------------------------------------------


def test_the_count_is_the_number_of_pending_items_and_matches_the_list(
    owner_engine: Engine, desks: tuple[Person, Person]
) -> None:
    one, _ = desks
    for _n in range(4):
        item(owner_engine, one)
    item(owner_engine, one, status="approved")
    item(owner_engine, one, status="rejected")
    item(owner_engine, one, status="expired")
    client = signed_in(one)
    listed = client.get(URL, params={"limit": 100}).json()["items"]
    assert client.get(f"{URL}/count").json() == {"pending": 4}
    assert len(listed) == 4


def test_the_count_goes_down_when_an_item_is_decided(
    owner_engine: Engine, desks: tuple[Person, Person]
) -> None:
    one, _ = desks
    first = item(owner_engine, one)
    item(owner_engine, one)
    client = signed_in(one)
    assert client.get(f"{URL}/count").json() == {"pending": 2}
    with owner_engine.begin() as c:
        c.execute(text("update review_items set status = 'approved' where id = :i"), {"i": first})
    assert client.get(f"{URL}/count").json() == {"pending": 1}


def test_the_count_is_zero_for_a_tenant_with_nothing_waiting(desks: tuple[Person, Person]) -> None:
    one, _ = desks
    assert signed_in(one).get(f"{URL}/count").json() == {"pending": 0}


# ---- 6. still a stub ---------------------------------------------------------------------------


def test_approve_reject_and_assign_are_still_not_built(
    owner_engine: Engine, desks: tuple[Person, Person]
) -> None:
    one, _ = desks
    review = item(owner_engine, one)
    client = signed_in(one)
    headers = {"X-CSRF-Token": client.cookies.get("csrf_token") or ""}
    for action, body in (
        ("approve", {"version": 1}),
        ("reject", {"version": 1, "reason": "x"}),
        ("assign", {"version": 1}),
    ):
        out = client.post(f"{URL}/{review}/{action}", json=body, headers=headers)
        assert out.status_code == 501, (action, out.status_code)
    with owner_engine.connect() as c:
        row = c.execute(
            text("select status, version from review_items where id = :i"), {"i": review}
        ).one()
    assert tuple(row) == ("pending", 1)


def test_the_detail_route_is_real_now_and_no_longer_501(
    desks: tuple[Person, Person],
) -> None:
    one, _ = desks
    # Superseded by PR 5: the detail is a real read-only route (an unknown id is 404).
    assert signed_in(one).get(f"{URL}/{uuid4()}").status_code == 404
