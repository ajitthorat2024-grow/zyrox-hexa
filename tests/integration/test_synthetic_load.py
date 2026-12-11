"""SYN1d: loading synthetic labels into `corrections`, on the real database.

Messages are inserted directly (no queue), so the dev worker cannot claim anything. A handful of
invented messages with `<key@synthetic.example>` Message-IDs; no mail text.
"""

from collections.abc import Iterator
from uuid import UUID

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError, IntegrityError

from tests.integration.fast_helpers import (
    add_embedding,
    add_message,
    cluster_vector,
    user_of,
)
from tests.integration.synthetic_helpers import (
    add_mail,
    classification_of,
    corrections_of,
    insert_correction,
    label,
    new_key,
)
from tests.integration.test_classify import (
    Admin,
    admin,  # noqa: F401 (fixture)
    api_uses_the_test_bucket,  # noqa: F401 (autouse fixture)
)
from zyrox.classify.corrections import correct
from zyrox.classify.fast import train
from zyrox.common.db import tenant_session
from zyrox.synthetic.load import load_labels


@pytest.fixture(autouse=True)
def clean(owner_engine: Engine, admin: Admin) -> Iterator[None]:  # noqa: F811
    yield
    with owner_engine.begin() as c:
        for table in ("fast_models", "email_embeddings"):
            c.execute(text(f"delete from {table} where tenant_id = :t"), {"t": admin[0].tenant_id})  # noqa: S608


def load(app_engine: Engine, tenant: UUID, labels: list) -> object:  # type: ignore[type-arg]
    with tenant_session(app_engine, tenant) as session:
        return load_labels(session, labels)


# ------------------------------------------------------------------ test 11: table rules


def test_a_row_written_the_old_way_is_a_human_row(
    owner_engine: Engine,
    admin: Admin,  # noqa: F811
) -> None:
    person, account = admin
    message = add_mail(owner_engine, person.tenant_id, account.id, new_key())
    with owner_engine.begin() as c:
        c.execute(
            text(
                "insert into corrections (tenant_id, inbound_message_id, user_id, field,"
                " old_value, new_value, reason) values (:t, :m, :u, 'topic', 'Delivery',"
                " 'Billing', 'invented reason')"
            ),
            {"t": person.tenant_id, "m": message, "u": user_of(owner_engine, person.tenant_id)},
        )
    assert corrections_of(owner_engine, message)[0][3] == "human"


def test_a_human_row_without_a_user_is_rejected(
    owner_engine: Engine,
    admin: Admin,  # noqa: F811
) -> None:
    person, account = admin
    message = add_mail(owner_engine, person.tenant_id, account.id, new_key())
    with pytest.raises(IntegrityError):
        insert_correction(owner_engine, person.tenant_id, message, source="human", user=None)


@pytest.mark.parametrize("source", ["synthetic", "synthetic_eval"])
def test_a_synthetic_row_without_a_user_is_accepted(
    owner_engine: Engine,
    admin: Admin,  # noqa: F811
    source: str,
) -> None:
    person, account = admin
    message = add_mail(owner_engine, person.tenant_id, account.id, new_key())
    insert_correction(owner_engine, person.tenant_id, message, source=source, user=None)
    assert corrections_of(owner_engine, message)[0][3:5] == (source, None)


def test_an_unknown_source_is_rejected(
    owner_engine: Engine,
    admin: Admin,  # noqa: F811
) -> None:
    person, account = admin
    message = add_mail(owner_engine, person.tenant_id, account.id, new_key())
    with pytest.raises(IntegrityError):
        insert_correction(owner_engine, person.tenant_id, message, source="robot", user=None)


def test_the_existing_correction_path_still_writes_a_human_row_with_its_user(
    app_engine: Engine,
    owner_engine: Engine,
    admin: Admin,  # noqa: F811
) -> None:
    person, account = admin
    user = user_of(owner_engine, person.tenant_id)
    message = add_mail(owner_engine, person.tenant_id, account.id, new_key())
    with tenant_session(app_engine, person.tenant_id) as session:
        outcome = correct(session, person.tenant_id, user, message, "topic", "Billing", "why")
    assert outcome == "ok"
    ((field, old, new, source, who, _),) = corrections_of(owner_engine, message)
    assert (field, old, new, source, who) == ("topic", "Delivery", "Billing", "human", user)


def test_the_app_role_cannot_slip_a_human_row_past_the_user_rule(
    app_engine: Engine,
    owner_engine: Engine,
    admin: Admin,  # noqa: F811
) -> None:
    person, account = admin
    message = add_mail(owner_engine, person.tenant_id, account.id, new_key())
    with (
        pytest.raises((IntegrityError, DBAPIError)),
        tenant_session(app_engine, person.tenant_id) as session,
    ):
        session.execute(
            text(
                "insert into corrections (tenant_id, inbound_message_id, user_id, field,"
                " old_value, new_value, reason, source) values (:t, :m, null, 'topic',"
                " 'Delivery', 'Billing', 'x', 'human')"
            ),
            {"t": person.tenant_id, "m": message},
        )


# ------------------------------------------------------------------ test 13: the loader


def test_the_loader_writes_topic_and_intent_rows_with_the_source_of_each_split(
    app_engine: Engine,
    owner_engine: Engine,
    admin: Admin,  # noqa: F811
) -> None:
    person, account = admin
    train_key, eval_key = new_key(), new_key()
    train_msg = add_mail(owner_engine, person.tenant_id, account.id, train_key)
    eval_msg = add_mail(
        owner_engine,
        person.tenant_id,
        account.id,
        eval_key,
        ai_topic="Billing",
        ai_intent="GENERAL",
    )
    labels = [
        label(train_key, topic="Billing", intent="INVOICE_REQUEST", split="train"),
        label(eval_key, topic="Delivery", intent="DELIVERY_ISSUE", split="eval"),
    ]
    report = load(app_engine, person.tenant_id, labels)
    assert report.loaded == 2  # type: ignore[attr-defined]
    assert report.not_yet_classified == 0 and report.spam == 0 and report.unknown == 0  # type: ignore[attr-defined]
    assert corrections_of(owner_engine, train_msg) == [
        ("intent", "DELIVERY_ISSUE", "INVOICE_REQUEST", "synthetic", None, "Synthetic label"),
        ("topic", "Delivery", "Billing", "synthetic", None, "Synthetic label"),
    ]
    assert corrections_of(owner_engine, eval_msg) == [
        ("intent", "GENERAL", "DELIVERY_ISSUE", "synthetic_eval", None, "Synthetic label"),
        ("topic", "Billing", "Delivery", "synthetic_eval", None, "Synthetic label"),
    ]


def test_a_label_the_ai_already_got_right_is_stored_as_a_confirmation(
    app_engine: Engine,
    owner_engine: Engine,
    admin: Admin,  # noqa: F811
) -> None:
    person, account = admin
    key = new_key()
    message = add_mail(owner_engine, person.tenant_id, account.id, key)
    load(app_engine, person.tenant_id, [label(key)])
    rows = corrections_of(owner_engine, message)
    assert [(r[0], r[1], r[2]) for r in rows] == [
        ("intent", "DELIVERY_ISSUE", "DELIVERY_ISSUE"),
        ("topic", "Delivery", "Delivery"),
    ]


def test_the_loader_leaves_the_ais_classification_unchanged(
    app_engine: Engine,
    owner_engine: Engine,
    admin: Admin,  # noqa: F811
) -> None:
    person, account = admin
    key = new_key()
    message = add_mail(owner_engine, person.tenant_id, account.id, key)
    before = classification_of(owner_engine, message)
    load(
        app_engine,
        person.tenant_id,
        [label(key, topic="Billing", intent="INVOICE_REQUEST")],
    )
    assert classification_of(owner_engine, message) == before


def test_the_loader_skips_unclassified_and_spam_messages_and_reports_counts(
    app_engine: Engine,
    owner_engine: Engine,
    admin: Admin,  # noqa: F811
) -> None:
    person, account = admin
    good, waiting, junk, nobody = new_key(), new_key(), new_key(), new_key()
    good_msg = add_mail(owner_engine, person.tenant_id, account.id, good)
    waiting_msg = add_mail(owner_engine, person.tenant_id, account.id, waiting, classified=False)
    junk_msg = add_mail(owner_engine, person.tenant_id, account.id, junk)
    labels = [
        label(good),
        label(waiting),
        label(junk, topic=None, intent=None, kind="spam"),
        label(nobody),  # no such message in this tenant
    ]
    report = load(app_engine, person.tenant_id, labels)
    assert (report.loaded, report.not_yet_classified, report.spam, report.unknown) == (  # type: ignore[attr-defined]
        1,
        1,
        1,
        1,
    )
    assert corrections_of(owner_engine, good_msg) != []
    assert corrections_of(owner_engine, waiting_msg) == []
    assert corrections_of(owner_engine, junk_msg) == []


def test_running_the_loader_twice_adds_nothing_the_second_time(
    app_engine: Engine,
    owner_engine: Engine,
    admin: Admin,  # noqa: F811
) -> None:
    person, account = admin
    key = new_key()
    message = add_mail(owner_engine, person.tenant_id, account.id, key)
    labels = [label(key, topic="Billing", intent="INVOICE_REQUEST")]
    first = load(app_engine, person.tenant_id, labels)
    rows = corrections_of(owner_engine, message)
    second = load(app_engine, person.tenant_id, labels)
    assert first.loaded == 1 and second.loaded == 0  # type: ignore[attr-defined]
    assert corrections_of(owner_engine, message) == rows


def test_a_message_classified_after_the_first_run_is_picked_up_by_the_next(
    app_engine: Engine,
    owner_engine: Engine,
    admin: Admin,  # noqa: F811
) -> None:
    person, account = admin
    key = new_key()
    message = add_mail(owner_engine, person.tenant_id, account.id, key, classified=False)
    labels = [label(key)]
    assert load(app_engine, person.tenant_id, labels).not_yet_classified == 1  # type: ignore[attr-defined]
    with owner_engine.begin() as c:
        c.execute(
            text(
                "insert into classifications (tenant_id, inbound_message_id, topic, intent,"
                " confidence, method, action_level) values (:t, :m, 'Delivery',"
                " 'DELIVERY_ISSUE', 0.9, 'llm', 'info_only')"
            ),
            {"t": person.tenant_id, "m": message},
        )
    assert load(app_engine, person.tenant_id, labels).loaded == 1  # type: ignore[attr-defined]
    assert len(corrections_of(owner_engine, message)) == 2


def test_a_human_label_on_the_message_does_not_stop_the_synthetic_one_or_get_changed(
    app_engine: Engine,
    owner_engine: Engine,
    admin: Admin,  # noqa: F811
) -> None:
    person, account = admin
    key = new_key()
    message = add_mail(owner_engine, person.tenant_id, account.id, key)
    user = user_of(owner_engine, person.tenant_id)
    insert_correction(
        owner_engine, person.tenant_id, message, source="human", user=user, new_value="Billing"
    )
    load(app_engine, person.tenant_id, [label(key)])
    sources = sorted(r[3] for r in corrections_of(owner_engine, message))
    assert sources.count("human") == 1  # untouched
    assert "synthetic" in sources


def test_the_loader_report_holds_counts_only(
    app_engine: Engine,
    owner_engine: Engine,
    admin: Admin,  # noqa: F811
) -> None:
    person, account = admin
    key = new_key()
    add_mail(owner_engine, person.tenant_id, account.id, key)
    report = load(app_engine, person.tenant_id, [label(key)])
    shown = " ".join(f"{k}={v}" for k, v in vars(report).items())
    assert key not in shown and "synthetic.example" not in shown
    assert all(isinstance(v, int) for v in vars(report).values())


# ------------------------------------------------------------------ test 14: the trainer


def labelled_with_vector(
    owner: Engine,
    tenant: UUID,
    account: UUID,
    topic_index: int,
    topic: str,
    source: str,
    user: UUID | None,
    rng_seed: int,
) -> UUID:
    import random

    message = add_message(owner, tenant, account)
    add_embedding(owner, tenant, message, cluster_vector(topic_index, random.Random(rng_seed)))  # noqa: S311
    insert_correction(
        owner, tenant, message, source=source, user=user, new_value=topic, old_value="Zz_old"
    )
    return message


def test_the_trainer_counts_human_and_synthetic_labels_but_not_the_held_out_split(
    app_engine: Engine,
    owner_engine: Engine,
    admin: Admin,  # noqa: F811
) -> None:
    person, account = admin
    tenant = person.tenant_id
    user = user_of(owner_engine, tenant)
    topics = ["Delivery", "Billing", "Returns"]
    n = 0
    for index, topic in enumerate(topics):
        for _ in range(8):  # 24 human
            n += 1
            labelled_with_vector(owner_engine, tenant, account.id, index, topic, "human", user, n)
        for _ in range(10):  # 30 synthetic, trained on
            n += 1
            labelled_with_vector(
                owner_engine, tenant, account.id, index, topic, "synthetic", None, n
            )
        for _ in range(7):  # 21 held out, never trained on
            n += 1
            labelled_with_vector(
                owner_engine, tenant, account.id, index, topic, "synthetic_eval", None, n
            )
    report = train(app_engine, tenant, "company")
    assert report.labelled == 54
    assert report.active is True


def test_with_only_held_out_labels_the_tier_has_nothing_to_train_on(
    app_engine: Engine,
    owner_engine: Engine,
    admin: Admin,  # noqa: F811
) -> None:
    person, account = admin
    tenant = person.tenant_id
    n = 0
    for index, topic in enumerate(["Delivery", "Billing", "Returns"]):
        for _ in range(20):
            n += 1
            labelled_with_vector(
                owner_engine, tenant, account.id, index, topic, "synthetic_eval", None, n
            )
    report = train(app_engine, tenant, "company")
    assert report.labelled == 0
    assert report.active is False
