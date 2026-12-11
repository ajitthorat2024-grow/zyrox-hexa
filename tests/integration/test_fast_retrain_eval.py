"""M4.4c: the eval reports rule, ml and llm accuracy separately, on the real database.

Mail and labels are inserted directly (no queue), so the dev worker cannot interfere. The eval
has no embedder: it only reads stored vectors.
"""

import json
from collections.abc import Iterator
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import Engine, text

from tests.integration.fast_helpers import add_message, literal, user_of
from tests.integration.fast_route_helpers import crafted_model, insert_model, vec
from tests.integration.test_classify import (
    Admin,
    admin,  # noqa: F401 (fixture)
    api_uses_the_test_bucket,  # noqa: F401 (autouse fixture)
)
from zyrox.classify.evaluation import Report, evaluate, format_report
from zyrox.common.storage import ObjectStore
from zyrox.llm import FakeBackend, LlmClient, get_client

OPTIMISTIC = "note: ml accuracy is optimistic (the model saw these messages)"


@pytest.fixture(autouse=True)
def clean_models(owner_engine: Engine, admin: Admin) -> Iterator[None]:  # noqa: F811
    yield
    with owner_engine.begin() as c:
        c.execute(text("delete from fast_models where tenant_id = :t"), {"t": admin[0].tenant_id})


INFO_ANSWER = json.dumps(
    {
        "action_level": "info_only",
        "topic": "Delivery",
        "intent": "DELIVERY_ISSUE",
        "order_id": None,
        "reason": "Invented reason",
    }
)
NEEDS_ACTION_ANSWER = json.dumps(
    {
        "action_level": "action_needed",
        "topic": "Delivery",
        "intent": "DELIVERY_ISSUE",
        "order_id": None,
        "reason": "Invented reason",
    }
)


class Llm:
    def __init__(self, answer: str = INFO_ANSWER) -> None:
        self.answer = answer
        self.asked = 0

    def client(self) -> LlmClient:
        def reply(*_: object) -> str:
            self.asked += 1
            return self.answer

        return get_client(fake=FakeBackend(reply))


def labelled(
    owner: Engine,
    admin: Admin,  # noqa: F811
    *,
    truth: str = "Delivery",
    first_ai: str = "Delivery",
    subject: str | None = None,
    vector: list[float] | None = None,
    embedding_model: str = "bge-m3",
    method: str | None = None,
) -> UUID:
    person, account = admin
    tenant = person.tenant_id
    message = add_message(owner, tenant, account.id)
    with owner.begin() as c:
        if subject is not None:
            c.execute(
                text("update inbound_messages set subject = :s where id = :m"),
                {"s": subject, "m": message},
            )
        if vector is not None:
            c.execute(
                text(
                    "insert into email_embeddings (message_id, tenant_id, model, embedding)"
                    " values (:m, :t, :model, cast(:v as vector))"
                ),
                {"m": message, "t": tenant, "model": embedding_model, "v": literal(vector)},
            )
        if method is not None:
            c.execute(
                text(
                    "insert into classifications (tenant_id, inbound_message_id, topic, intent,"
                    " confidence, method, action_level) values (:t, :m, :topic,"
                    " 'DELIVERY_ISSUE', 0.9, :method, 'info_only')"
                ),
                {"t": tenant, "m": message, "topic": first_ai, "method": method},
            )
        c.execute(
            text(
                "insert into corrections (tenant_id, inbound_message_id, user_id, field,"
                " old_value, new_value, reason) values (:t, :m, :u, 'topic', :o, :n,"
                " 'invented reason')"
            ),
            {"t": tenant, "m": message, "u": user_of(owner, tenant), "o": first_ai, "n": truth},
        )
    return message


def live(
    app_engine: Engine,
    store: ObjectStore,
    admin: Admin,  # noqa: F811 (fixture used as a parameter)
    llm: Llm,
    **options: Any,
) -> Report:
    return evaluate(app_engine, store, llm.client(), admin[0].tenant_id, **options)


def test_stored_mode_groups_by_the_stored_classification_method(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    admin: Admin,  # noqa: F811
) -> None:
    labelled(owner_engine, admin, method="ml")
    labelled(owner_engine, admin, method="ml")
    labelled(owner_engine, admin, method="llm", first_ai="Billing")
    labelled(owner_engine, admin, method="rule")
    labelled(owner_engine, admin, method=None)  # never classified: "unknown"
    llm = Llm()
    report = live(app_engine, store, admin, llm, stored=True)
    assert report.by_method == {"ml": [2, 2], "llm": [1, 0], "rule": [1, 1], "unknown": [1, 1]}
    assert llm.asked == 0


def test_live_mode_answers_a_sure_mail_with_the_fast_model_and_never_asks_the_llm(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    admin: Admin,  # noqa: F811
) -> None:
    insert_model(owner_engine, admin[0].tenant_id)
    labelled(owner_engine, admin, vector=vec(0))
    llm = Llm()
    report = live(app_engine, store, admin, llm)
    assert report.by_method == {"ml": [1, 1]} and llm.asked == 0
    text_out = format_report(report)
    assert "ml: 1 messages, 1 correct (100%)" in text_out and OPTIMISTIC in text_out


@pytest.mark.parametrize(
    "case", ["no_vector", "no_model", "inactive_model", "other_embedding_model"]
)
def test_live_mode_sends_the_mail_to_the_llm_without_a_matching_active_model_and_vector(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    admin: Admin,  # noqa: F811
    case: str,
) -> None:
    tenant = admin[0].tenant_id
    if case == "inactive_model":
        insert_model(owner_engine, tenant, active=False)
    elif case != "no_model":
        insert_model(owner_engine, tenant)
    labelled(
        owner_engine,
        admin,
        vector=None if case == "no_vector" else vec(0),
        embedding_model="another-embedder" if case == "other_embedding_model" else "bge-m3",
    )
    llm = Llm()
    report = live(app_engine, store, admin, llm)
    assert set(report.by_method) == {"llm"} and llm.asked == 1


def test_use_fast_false_sends_every_non_rule_mail_to_the_llm(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    admin: Admin,  # noqa: F811
) -> None:
    insert_model(owner_engine, admin[0].tenant_id)
    labelled(owner_engine, admin, vector=vec(0))
    labelled(owner_engine, admin, vector=vec(0))
    llm = Llm()
    report = live(app_engine, store, admin, llm, use_fast=False)
    assert report.by_method == {"llm": [2, 2]} and llm.asked == 2


def test_rules_still_win_over_the_fast_model_in_live_mode(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    admin: Admin,  # noqa: F811
) -> None:
    insert_model(owner_engine, admin[0].tenant_id)
    labelled(owner_engine, admin, truth="Refunds", subject="Where is my refund?", vector=vec(0))
    llm = Llm()
    report = live(app_engine, store, admin, llm)
    assert report.by_method == {"rule": [1, 1]} and llm.asked == 0


def test_a_topic_that_needs_action_never_takes_the_fast_path_in_live_mode(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    admin: Admin,  # noqa: F811
) -> None:
    risky = crafted_model(
        profile={
            "Delivery": {"intent": "DELIVERY_ISSUE", "action_level": "action_needed"},
            "Billing": {"intent": "INVOICE_REQUEST", "action_level": "info_only"},
        }
    )
    insert_model(owner_engine, admin[0].tenant_id, model=risky)
    labelled(owner_engine, admin, vector=vec(0))
    llm = Llm(NEEDS_ACTION_ANSWER)  # the LLM may be asked several times for such a mail
    report = live(app_engine, store, admin, llm)
    assert set(report.by_method) == {"llm"} and llm.asked >= 1


def test_the_live_eval_leaves_the_stored_vectors_and_models_unchanged(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    admin: Admin,  # noqa: F811
) -> None:
    tenant = admin[0].tenant_id
    insert_model(owner_engine, tenant)
    labelled(owner_engine, admin)  # no stored vector: the eval must not make one
    live(app_engine, store, admin, Llm())
    with owner_engine.connect() as c:
        vectors = c.execute(
            text("select count(*) from email_embeddings where tenant_id = :t"), {"t": tenant}
        ).scalar_one()
        versions = c.execute(
            text("select count(*) from fast_models where tenant_id = :t"), {"t": tenant}
        ).scalar_one()
    assert (vectors, versions) == (0, 1)


def test_the_report_text_holds_counts_and_names_only(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    admin: Admin,  # noqa: F811
) -> None:
    insert_model(owner_engine, admin[0].tenant_id)
    labelled(owner_engine, admin, vector=vec(0), subject="Invented subject words")
    report_text = format_report(live(app_engine, store, admin, Llm()))
    assert "Invented subject words" not in report_text and "@" not in report_text
