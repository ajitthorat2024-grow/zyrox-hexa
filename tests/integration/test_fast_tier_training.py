"""M4.4a: training the per-tenant fast model and the cold-start rules (synthetic vectors only)."""

import json
import logging
from collections.abc import Iterator
from typing import Any

import pytest
from sqlalchemy import Engine, text

from scripts import train_fast_tier
from tests.integration.conftest import make_person  # noqa: F401 (fixture)
from tests.integration.fast_helpers import (
    add_account,
    add_message,
    label,
    models,
    seed,
    user_of,
)
from tests.integration.test_classify import Admin, admin  # noqa: F401 (fixtures)
from zyrox.classify.fast import TrainReport, train

CLEAN = {"Delivery": 20, "Billing": 20, "Returns": 10}  # 50 labels, 3 topics, separable


@pytest.fixture(autouse=True)
def clean_fast_tables(owner_engine: Engine, admin: Admin) -> Iterator[None]:  # noqa: F811
    yield
    with owner_engine.begin() as c:
        c.execute(text("delete from fast_models where tenant_id = :t"), {"t": admin[0].tenant_id})


def run(app_engine: Engine, admin: Admin, mailbox: str = "company") -> TrainReport:  # noqa: F811
    return train(app_engine, admin[0].tenant_id, mailbox)


def test_fewer_than_50_labels_keeps_the_tier_off(
    app_engine: Engine,
    owner_engine: Engine,
    admin: Admin,  # noqa: F811
) -> None:
    person, _ = admin
    seed(owner_engine, person.tenant_id, {"Delivery": 15, "Billing": 15, "Returns": 10})
    report = run(app_engine, admin)
    assert report.active is False
    assert "not enough labels" in report.reason
    assert report.labelled == 40
    assert not any(m.active for m in models(owner_engine, person.tenant_id))  # type: ignore[attr-defined]


def test_no_labels_at_all_is_not_an_error(
    app_engine: Engine,
    owner_engine: Engine,
    admin: Admin,  # noqa: F811
) -> None:
    report = run(app_engine, admin)
    assert (report.active, report.labelled) == (False, 0)
    assert "not enough labels" in report.reason


def test_50_clean_labels_with_two_or_more_per_topic_switch_the_tier_on(
    app_engine: Engine,
    owner_engine: Engine,
    admin: Admin,  # noqa: F811
) -> None:
    person, _ = admin
    seed(owner_engine, person.tenant_id, CLEAN)
    report = run(app_engine, admin)
    assert report.active is True and report.version == 1
    assert report.labelled == 50 and report.topics == CLEAN
    assert report.accuracy >= 0.95
    (stored,) = models(owner_engine, person.tenant_id)
    assert stored.active is True and stored.trained_on == 50  # type: ignore[attr-defined]
    assert stored.mailbox_type == "company"  # type: ignore[attr-defined]


def test_a_topic_with_one_example_is_left_out_and_named_in_the_reason(
    app_engine: Engine,
    owner_engine: Engine,
    admin: Admin,  # noqa: F811
) -> None:
    person, _ = admin
    seed(owner_engine, person.tenant_id, {"Delivery": 26, "Billing": 25, "Rareone": 1})
    report = run(app_engine, admin)
    assert "Rareone" not in report.topics
    assert "Rareone" in report.reason
    assert report.active is True  # the other 51 labels still meet the bar


def test_leaving_a_thin_topic_out_can_drop_the_rest_below_50(
    app_engine: Engine,
    owner_engine: Engine,
    admin: Admin,  # noqa: F811
) -> None:
    person, _ = admin
    seed(owner_engine, person.tenant_id, {"Delivery": 25, "Billing": 24, "Rareone": 1})
    report = run(app_engine, admin)  # 50 labels, but only 49 usable
    assert report.active is False
    assert "Rareone" in report.reason


def test_a_topic_with_exactly_two_examples_is_kept(
    app_engine: Engine,
    owner_engine: Engine,
    admin: Admin,  # noqa: F811
) -> None:
    person, _ = admin
    seed(owner_engine, person.tenant_id, {"Delivery": 24, "Billing": 24, "Tiny": 2})
    report = run(app_engine, admin)  # k = min(5, 2) = 2 folds: must not crash
    assert report.topics.get("Tiny") == 2 and report.active is True


def test_labels_that_do_not_follow_the_vectors_stay_below_95_percent(
    app_engine: Engine,
    owner_engine: Engine,
    admin: Admin,  # noqa: F811
) -> None:
    person, _ = admin
    seed(owner_engine, person.tenant_id, {"Delivery": 20, "Billing": 20, "Returns": 20}, noisy=True)
    report = run(app_engine, admin)
    assert report.accuracy < 0.95
    assert report.active is False
    assert not any(m.active for m in models(owner_engine, person.tenant_id))  # type: ignore[attr-defined]


def test_the_threshold_is_between_090_and_099(
    app_engine: Engine,
    owner_engine: Engine,
    admin: Admin,  # noqa: F811
) -> None:
    person, _ = admin
    seed(owner_engine, person.tenant_id, CLEAN)
    report = run(app_engine, admin)
    assert 0.90 <= report.threshold <= 0.99
    (stored,) = models(owner_engine, person.tenant_id)
    assert stored.threshold == pytest.approx(report.threshold)  # type: ignore[attr-defined]
    assert 0.0 <= stored.accuracy <= 1.0  # type: ignore[attr-defined]


def test_training_twice_gives_the_same_accuracy_a_new_version_and_keeps_the_old_row(
    app_engine: Engine,
    owner_engine: Engine,
    admin: Admin,  # noqa: F811
) -> None:
    person, _ = admin
    seed(owner_engine, person.tenant_id, CLEAN)
    first, second = run(app_engine, admin), run(app_engine, admin)
    assert first.accuracy == second.accuracy
    assert (first.version, second.version) == (1, 2)
    assert [m.version for m in models(owner_engine, person.tenant_id)] == [1, 2]  # type: ignore[attr-defined]


def test_the_model_is_stored_as_json_coefficients_not_a_pickle(
    app_engine: Engine,
    owner_engine: Engine,
    admin: Admin,  # noqa: F811
) -> None:
    person, _ = admin
    seed(owner_engine, person.tenant_id, CLEAN)
    run(app_engine, admin)
    with owner_engine.connect() as c:
        columns = set(
            c.execute(
                text(
                    "select column_name from information_schema.columns"
                    " where table_name = 'fast_models'"
                )
            ).scalars()
        )
        stored: Any = c.execute(
            text("select model from fast_models where tenant_id = :t"), {"t": person.tenant_id}
        ).scalar_one()
    assert "blob" not in columns and "model" in columns
    model = json.loads(json.dumps(stored))  # plain JSON all the way down
    assert sorted(model["topics"]) == sorted(CLEAN)
    assert len(model["weights"]) == len(model["intercepts"]) == len(CLEAN)
    assert all(len(w) == 1024 for w in model["weights"])
    assert all(isinstance(x, float) for x in model["intercepts"])


def test_a_topic_that_ever_needed_action_never_enters_the_model(
    app_engine: Engine,
    owner_engine: Engine,
    admin: Admin,  # noqa: F811
) -> None:
    person, _ = admin
    seed(
        owner_engine,
        person.tenant_id,
        {"Delivery": 20, "Billing": 20, "Returns": 10, "Complaint": 10},
        action_needed=frozenset({"Complaint"}),
    )
    report = run(app_engine, admin)
    assert "Complaint" not in report.topics
    (stored,) = models(owner_engine, person.tenant_id)
    assert "Complaint" not in stored.topics  # type: ignore[attr-defined]
    assert "Complaint" not in json.dumps(stored.model)  # type: ignore[attr-defined]


def test_only_the_newest_label_of_a_message_counts(
    app_engine: Engine,
    owner_engine: Engine,
    admin: Admin,  # noqa: F811
) -> None:
    person, _ = admin
    made = seed(owner_engine, person.tenant_id, CLEAN)
    user = user_of(owner_engine, person.tenant_id)
    label(  # a later correction moves one Returns mail to Billing
        owner_engine, person.tenant_id, user, made[-1], "Billing", when="now() + interval '1 hour'"
    )
    report = run(app_engine, admin)
    assert report.labelled == 50
    assert report.topics["Billing"] == 21 and report.topics["Returns"] == 9


def test_messages_without_an_embedding_are_skipped(
    app_engine: Engine,
    owner_engine: Engine,
    admin: Admin,  # noqa: F811
) -> None:
    person, _ = admin
    seed(owner_engine, person.tenant_id, CLEAN)
    account = add_account(owner_engine, person.tenant_id)
    user = user_of(owner_engine, person.tenant_id)
    for _ in range(3):
        label(
            owner_engine,
            person.tenant_id,
            user,
            add_message(owner_engine, person.tenant_id, account),
            "Billing",
        )
    assert run(app_engine, admin).labelled == 50


def test_each_mailbox_type_trains_on_its_own_labels(
    app_engine: Engine,
    owner_engine: Engine,
    admin: Admin,  # noqa: F811
) -> None:
    person, _ = admin
    seed(owner_engine, person.tenant_id, CLEAN, mailbox_type="company")
    seed(owner_engine, person.tenant_id, {"Friends": 10, "Bills": 10}, mailbox_type="personal")
    assert run(app_engine, admin, "company").labelled == 50
    personal = run(app_engine, admin, "personal")
    assert personal.labelled == 20 and personal.active is False


def test_another_tenants_labels_are_never_used(
    app_engine: Engine,
    owner_engine: Engine,
    admin: Admin,  # noqa: F811
    make_person: Any,  # noqa: F811
) -> None:
    person, _ = admin
    other = make_person(role="admin")
    seed(owner_engine, other.tenant_id, CLEAN)
    seed(owner_engine, person.tenant_id, {"Delivery": 5})
    report = run(app_engine, admin)
    assert report.labelled == 5 and report.active is False
    with owner_engine.begin() as c:  # leave nothing behind for the other tenant
        c.execute(text("delete from fast_models where tenant_id = :t"), {"t": other.tenant_id})
        for table in ("corrections", "classifications", "inbound_messages", "channel_accounts"):
            c.execute(text(f"delete from {table} where tenant_id = :t"), {"t": other.tenant_id})  # noqa: S608


def test_the_report_and_logs_hold_names_and_counts_never_mail_text(
    app_engine: Engine,
    owner_engine: Engine,
    admin: Admin,  # noqa: F811
    caplog: pytest.LogCaptureFixture,
) -> None:
    person, _ = admin
    seed(owner_engine, person.tenant_id, CLEAN)
    caplog.set_level(logging.DEBUG)
    report = run(app_engine, admin)
    assert isinstance(report.reason, str) and len(report.reason) < 300
    assert all(isinstance(k, str) and isinstance(v, int) for k, v in report.topics.items())
    assert "Invented subject" not in caplog.text and "sender@example.test" not in caplog.text


def test_the_script_prints_the_report_for_a_tenant(
    app_engine: Engine,
    owner_engine: Engine,
    admin: Admin,  # noqa: F811
    capsys: pytest.CaptureFixture[str],
) -> None:
    person, _ = admin
    seed(owner_engine, person.tenant_id, CLEAN)
    code = train_fast_tier.main(["--tenant", str(person.tenant_id), "--mailbox", "company"])
    out = capsys.readouterr().out
    assert code == 0
    assert "50" in out and "Delivery" in out
    assert "Invented subject" not in out


def test_the_script_refuses_an_unknown_mailbox_type() -> None:
    with pytest.raises(SystemExit):
        train_fast_tier.main(["--tenant", "00000000-0000-0000-0000-000000000000", "--mailbox", "x"])


def test_training_changes_no_classification(
    app_engine: Engine,
    owner_engine: Engine,
    admin: Admin,  # noqa: F811
) -> None:
    person, _ = admin
    seed(owner_engine, person.tenant_id, CLEAN)
    q = text(
        "select inbound_message_id, topic, intent, method from classifications"
        " where tenant_id = :t order by inbound_message_id"
    )
    with owner_engine.connect() as c:
        before = c.execute(q, {"t": person.tenant_id}).all()
    run(app_engine, admin)
    with owner_engine.connect() as c:
        assert c.execute(q, {"t": person.tenant_id}).all() == before
