"""CLS-FIX-b: a phrase-rule mail is stored with an action level and shows under "Needs you"."""

from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from apps.api.main import app
from tests.integration.helpers import API, sign_in_fully
from tests.integration.test_classify import (
    Admin,
    admin,  # noqa: F401  (the fixture)
    api_uses_the_test_bucket,  # noqa: F401  (autouse fixture)
    classify_all,
    feed,
    row,
)
from zyrox.common.storage import ObjectStore
from zyrox.llm import get_client


def test_a_rule_matched_mail_is_stored_with_an_action_level(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    admin: Admin,  # noqa: F811
) -> None:
    _person, account = admin
    message = feed(app_engine, store, account, "gmail_reply_plain")
    classify_all(app_engine, store, get_client())
    found = row(owner_engine, message)
    assert (found.method, found.needs_person) == ("rule", False)
    assert found.action_level == "action_needed"


def test_a_rule_matched_mail_is_listed_and_counted_under_needs_you(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    admin: Admin,  # noqa: F811
) -> None:
    person, account = admin
    message = feed(app_engine, store, account, "gmail_reply_plain")
    classify_all(app_engine, store, get_client())
    web = TestClient(app)
    sign_in_fully(web, person)

    listed = web.get(f"{API}/messages", params={"needs_you": "true", "limit": 100}).json()["items"]
    counts = web.get(f"{API}/messages/topic-counts", params={"needs_you": "true"}).json()
    assert [i["id"] for i in listed] == [str(message)]
    assert counts == {"All": 1, "Refunds": 1}
    assert counts["All"] == len(listed)


def test_a_rule_row_stored_before_the_fix_with_a_blank_level_is_not_under_needs_you(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    admin: Admin,  # noqa: F811
) -> None:
    person, account = admin
    feed(app_engine, store, account, "gmail_reply_plain")
    classify_all(app_engine, store, get_client())
    with owner_engine.begin() as c:  # make it look like an old row
        c.execute(
            text("update classifications set action_level = null where tenant_id = :t"),
            {"t": person.tenant_id},
        )
    web = TestClient(app)
    sign_in_fully(web, person)
    assert web.get(f"{API}/messages", params={"needs_you": "true"}).json()["items"] == []
    assert web.get(f"{API}/messages/topic-counts", params={"needs_you": "true"}).json() == {
        "All": 0
    }
