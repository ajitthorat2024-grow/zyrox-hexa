"""SYN1d: the eval reports human, synthetic and held-out accuracy apart (real database)."""

import re
from uuid import UUID

from sqlalchemy import Engine, text

from tests.integration.fast_helpers import add_message, user_of
from tests.integration.synthetic_helpers import insert_correction
from tests.integration.test_classify import (
    Admin,
    admin,  # noqa: F401 (fixture)
    api_uses_the_test_bucket,  # noqa: F401 (autouse fixture)
)
from tests.integration.test_fast_retrain_eval import Llm, live
from zyrox.classify.evaluation import format_report
from zyrox.common.storage import ObjectStore


def labelled_by(
    owner: Engine,
    admin: Admin,  # noqa: F811
    source: str,
    *,
    truth: str = "Delivery",
    first_ai: str = "Delivery",
) -> UUID:
    person, account = admin
    message = add_message(owner, person.tenant_id, account.id)
    with owner.begin() as c:
        c.execute(
            text(
                "insert into classifications (tenant_id, inbound_message_id, topic, intent,"
                " confidence, method, action_level) values (:t, :m, :topic, 'DELIVERY_ISSUE',"
                " 0.9, 'llm', 'info_only')"
            ),
            {"t": person.tenant_id, "m": message, "topic": first_ai},
        )
    insert_correction(
        owner,
        person.tenant_id,
        message,
        source=source,
        user=user_of(owner, person.tenant_id) if source == "human" else None,
        new_value=truth,
        old_value=first_ai,
    )
    return message


def pair(report: object, name: str) -> list[int]:
    return list(report.by_source.get(name, [0, 0]))  # type: ignore[attr-defined]


def test_stored_mode_scores_each_source_apart(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    admin: Admin,  # noqa: F811
) -> None:
    labelled_by(owner_engine, admin, "human")
    labelled_by(owner_engine, admin, "human", truth="Billing")
    labelled_by(owner_engine, admin, "synthetic")
    labelled_by(owner_engine, admin, "synthetic_eval", truth="Billing")
    llm = Llm()
    report = live(app_engine, store, admin, llm, stored=True)
    assert pair(report, "human") == [2, 1]
    assert pair(report, "synthetic") == [1, 1]
    assert pair(report, "synthetic_eval") == [1, 0]
    assert llm.asked == 0
    lines = format_report(report).splitlines()
    assert any(ln.startswith("human labels") and "2, 1 correct (50%)" in ln for ln in lines)
    assert any("held out" in ln and "1, 0 correct (0%)" in ln for ln in lines)


def test_live_mode_scores_each_source_apart(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    admin: Admin,  # noqa: F811
) -> None:
    labelled_by(owner_engine, admin, "human")
    labelled_by(owner_engine, admin, "synthetic")
    labelled_by(owner_engine, admin, "synthetic_eval", truth="Billing")
    llm = Llm()  # always answers Delivery
    report = live(app_engine, store, admin, llm)
    assert pair(report, "human") == [1, 1]
    assert pair(report, "synthetic") == [1, 1]
    assert pair(report, "synthetic_eval") == [1, 0]
    assert llm.asked == 3


def test_with_only_synthetic_labels_the_eval_still_runs(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    admin: Admin,  # noqa: F811
) -> None:
    labelled_by(owner_engine, admin, "synthetic")
    labelled_by(owner_engine, admin, "synthetic_eval")
    report = live(app_engine, store, admin, Llm(), stored=True)
    assert report.labelled == 2
    assert pair(report, "human") == [0, 0]
    assert not re.search(r"^human labels: [1-9]", format_report(report), re.M)


def test_with_no_labels_nothing_is_scored(
    app_engine: Engine,
    store: ObjectStore,
    admin: Admin,  # noqa: F811
) -> None:
    assert live(app_engine, store, admin, Llm(), stored=True).labelled == 0


def test_the_per_source_report_holds_no_mail_text_or_address(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    admin: Admin,  # noqa: F811
) -> None:
    labelled_by(owner_engine, admin, "synthetic")
    text_out = format_report(live(app_engine, store, admin, Llm(), stored=True))
    assert "Invented subject" not in text_out
    assert "@" not in text_out and "example" not in text_out
