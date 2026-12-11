"""SYN1d review fixes: people's labels count and win; synthetic rows stay out of people's views.

Real database. Messages are inserted directly. Invented data only.
"""

import random
from collections.abc import Iterator
from uuid import UUID

import pytest
from sqlalchemy import Engine, text

from tests.integration.fast_helpers import add_embedding, add_message, cluster_vector, user_of
from tests.integration.synthetic_helpers import (
    add_mail,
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
from tests.integration.test_fast_retrain_eval import Llm, live
from zyrox.classify import fast
from zyrox.classify.corrections import examples
from zyrox.common.db import tenant_session
from zyrox.common.storage import ObjectStore
from zyrox.inbox.service import detail
from zyrox.synthetic.load import load_labels

OLDER = "now() - interval '1 hour'"


@pytest.fixture(autouse=True)
def clean(owner_engine: Engine, admin: Admin) -> Iterator[None]:  # noqa: F811
    yield
    with owner_engine.begin() as c:
        c.execute(
            text("delete from email_embeddings where tenant_id = :t"), {"t": admin[0].tenant_id}
        )


def corrections_total(owner: Engine) -> int:
    with owner.connect() as c:
        return int(c.execute(text("select corrections_total from ops_stats()")).scalar_one())


# (1) the "changes made by people" metric


def test_the_corrections_metric_counts_only_changes_made_by_people(
    owner_engine: Engine,
    admin: Admin,  # noqa: F811
) -> None:
    person, account = admin
    tenant = person.tenant_id
    user = user_of(owner_engine, tenant)
    before = corrections_total(owner_engine)
    for source, who in (("human", user), ("synthetic", None), ("synthetic_eval", None)):
        message = add_mail(owner_engine, tenant, account.id, new_key())
        insert_correction(
            owner_engine, tenant, message, source=source, user=who, old_value="Delivery",
            new_value="Billing",
        )  # fmt: skip
    assert corrections_total(owner_engine) - before == 1


# (2) the example bank


def test_the_example_bank_holds_only_corrections_made_by_people(
    app_engine: Engine,
    owner_engine: Engine,
    admin: Admin,  # noqa: F811
) -> None:
    person, account = admin
    tenant = person.tenant_id
    user = user_of(owner_engine, tenant)
    made = {}
    for source, who in (("human", user), ("synthetic", None), ("synthetic_eval", None)):
        message = add_mail(owner_engine, tenant, account.id, new_key())
        insert_correction(
            owner_engine, tenant, message, source=source, user=who, old_value="Delivery",
            new_value="Billing",
        )  # fmt: skip
        made[source] = message
    with tenant_session(app_engine, tenant) as session:
        bank = examples(session, limit=50)
    ids = {m for m, _, _ in bank}
    assert made["human"] in ids
    assert made["synthetic"] not in ids
    assert made["synthetic_eval"] not in ids


# (3) a person's label wins


@pytest.mark.parametrize("field", ["topic", "intent"])
def test_the_loader_skips_a_field_a_person_has_already_labelled(
    app_engine: Engine,
    owner_engine: Engine,
    admin: Admin,  # noqa: F811
    field: str,
) -> None:
    person, account = admin
    tenant = person.tenant_id
    key = new_key()
    message = add_mail(owner_engine, tenant, account.id, key)
    insert_correction(
        owner_engine, tenant, message, source="human", user=user_of(owner_engine, tenant),
        field=field, old_value="Delivery", new_value="Billing",
    )  # fmt: skip
    with tenant_session(app_engine, tenant) as session:
        report = load_labels(session, [label(key, topic="Delivery", intent="DELIVERY_ISSUE")])
    rows = corrections_of(owner_engine, message)
    assert not any(r[0] == field and r[3] != "human" for r in rows)
    assert report.unknown == 0 and report.spam == 0


def test_a_message_a_person_has_fully_labelled_is_not_counted_as_loaded(
    app_engine: Engine,
    owner_engine: Engine,
    admin: Admin,  # noqa: F811
) -> None:
    person, account = admin
    tenant = person.tenant_id
    user = user_of(owner_engine, tenant)
    key = new_key()
    message = add_mail(owner_engine, tenant, account.id, key)
    for field in ("topic", "intent"):
        insert_correction(
            owner_engine, tenant, message, source="human", user=user, field=field,
            old_value="X", new_value="Y",
        )  # fmt: skip
    with tenant_session(app_engine, tenant) as session:
        report = load_labels(session, [label(key)])
    assert report.loaded == 0
    assert {r[3] for r in corrections_of(owner_engine, message)} == {"human"}


def test_the_training_query_prefers_the_persons_label_even_if_a_synthetic_one_is_newer(
    app_engine: Engine,
    owner_engine: Engine,
    admin: Admin,  # noqa: F811
) -> None:
    person, account = admin
    tenant = person.tenant_id
    message = add_message(owner_engine, tenant, account.id)
    add_embedding(owner_engine, tenant, message, cluster_vector(0, random.Random(1)))  # noqa: S311
    insert_correction(
        owner_engine, tenant, message, source="human", user=user_of(owner_engine, tenant),
        old_value="Delivery", new_value="Billing", when=OLDER,
    )  # fmt: skip
    insert_correction(
        owner_engine, tenant, message, source="synthetic", user=None,
        old_value="Delivery", new_value="Returns",
    )  # fmt: skip
    with tenant_session(app_engine, tenant) as session:
        rows = session.execute(fast._LABELS, {"mt": "company"}).all()
    assert [r.topic for r in rows] == ["Billing"]


def test_the_eval_prefers_the_persons_label_even_if_a_synthetic_one_is_newer(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    admin: Admin,  # noqa: F811
) -> None:
    person, account = admin
    tenant = person.tenant_id
    message = add_message(owner_engine, tenant, account.id)
    insert_correction(
        owner_engine, tenant, message, source="human", user=user_of(owner_engine, tenant),
        old_value="Delivery", new_value="Billing", when=OLDER,
    )  # fmt: skip
    insert_correction(
        owner_engine, tenant, message, source="synthetic", user=None,
        old_value="Delivery", new_value="Delivery",
    )  # fmt: skip
    report = live(app_engine, store, admin, Llm(), stored=True)
    assert report.labelled == 1
    assert list(report.by_source.get("human", [0, 0])) == [1, 0]  # truth Billing, AI said Delivery
    assert list(report.by_source.get("synthetic", [0, 0])) == [0, 0]


# (4) the Inbox "corrected" flag


def test_the_inbox_shows_corrected_only_when_a_person_corrected_the_message(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    admin: Admin,  # noqa: F811
) -> None:
    person, account = admin
    tenant = person.tenant_id
    synthetic_only = add_mail(owner_engine, tenant, account.id, new_key())
    insert_correction(owner_engine, tenant, synthetic_only, source="synthetic", user=None)
    held_out = add_mail(owner_engine, tenant, account.id, new_key())
    insert_correction(owner_engine, tenant, held_out, source="synthetic_eval", user=None)
    by_person = add_mail(owner_engine, tenant, account.id, new_key())
    insert_correction(
        owner_engine, tenant, by_person, source="human", user=user_of(owner_engine, tenant)
    )

    def corrected(message: UUID) -> object:
        with tenant_session(app_engine, tenant) as session:
            found = detail(session, store, message)
        assert found is not None and found.classification is not None
        return found.classification["corrected"]

    assert corrected(synthetic_only) is False
    assert corrected(held_out) is False
    assert corrected(by_person) is True
