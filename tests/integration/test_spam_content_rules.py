"""SYN-FIX-c: the spam-check job with the content rules, on the real database (ADR-0021).

Assumed: `zyrox.spam.make_handler(store)` still takes only the store and loads the real
`policies/spam_phrases.yml`; the rule ids are stored in `spam_verdicts.filters` as
`F5:content:<rule id>`. Mail text comes only from the synthetic generator.
"""

import dataclasses
import json
import logging
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from uuid import UUID

import pytest
from sqlalchemy import Engine, text

from tests.integration.fast_helpers import user_of
from tests.integration.helpers import Person
from tests.integration.respam_helpers import (
    account_ref,
    clean_up,
    mails,
    normal_mail,
    spam_mail,
    state_of,
    to_eml,
    verdicts_of,
)
from zyrox.common.db import tenant_session
from zyrox.common.storage import ObjectStore
from zyrox.connectors.base import ChannelAccountRef, RawMessage
from zyrox.ingest import ingest
from zyrox.preprocess import make_handler as preprocess_handler
from zyrox.queue import run_once
from zyrox.spam import make_handler as spam_handler
from zyrox.spam.filters import content_rules
from zyrox.spam.policy import load_policy
from zyrox.spam.service import block_sender, release
from zyrox.synthetic.emails import DATA, SyntheticEmail

Admin = tuple[Person, ChannelAccountRef]


@pytest.fixture
def admin(make_person: Callable[..., Person], owner_engine: Engine) -> Iterator[Admin]:
    person = make_person(role="admin")
    yield person, account_ref(owner_engine, person.tenant_id)
    clean_up(owner_engine, [person.tenant_id])


def run_all(app_engine: Engine, store: ObjectStore) -> None:
    handlers = {"preprocess": preprocess_handler(store), "spam_check": spam_handler(store)}
    while run_once(app_engine, handlers):
        pass


def process(
    app_engine: Engine, store: ObjectStore, account: ChannelAccountRef, mail: SyntheticEmail
) -> UUID:
    result = ingest(app_engine, store, account, RawMessage("x", to_eml(mail), datetime.now(UTC)))
    assert result.message_id is not None
    run_all(app_engine, store)
    return result.message_id


def classify_jobs(owner: Engine, tenant: UUID) -> int:
    with owner.connect() as c:
        return int(
            c.execute(
                text("select count(*) from jobs where tenant_id = :t and kind = 'classify'"),
                {"t": tenant},
            ).scalar_one()
        )


def stopped_spam() -> SyntheticEmail:
    policy = load_policy()
    for mail in mails():
        if mail.is_spam and content_rules(mail.subject, mail.body, policy) is not None:
            return mail
    raise AssertionError("no generated spam mail is stopped by the real rules")


def test_a_mail_with_two_independent_hits_ends_in_spam_with_the_rule_ids_stored(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, admin: Admin
) -> None:
    person, account = admin
    message = process(app_engine, store, account, stopped_spam())
    assert state_of(owner_engine, message) == "spam"
    ((verdict, reason, filters),) = verdicts_of(owner_engine, message)
    assert (verdict, reason) == ("spam", "spam")
    assert len(filters) >= 2
    assert all(f.startswith("F5:content:") for f in filters)
    assert classify_jobs(owner_engine, person.tenant_id) == 0


@pytest.mark.parametrize("template", DATA["spam"])
def test_each_spam_template_goes_to_spam_and_never_to_classification(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, admin: Admin, template: str
) -> None:
    person, account = admin
    subject, body = template.split("|", 1)
    mail = dataclasses.replace(
        spam_mail(), subject=subject.format(n=50000), body=body.format(n=50000)
    )
    message = process(app_engine, store, account, mail)
    assert state_of(owner_engine, message) == "spam"
    assert verdicts_of(owner_engine, message)[0][0] == "spam"
    assert classify_jobs(owner_engine, person.tenant_id) == 0


def test_a_normal_mail_still_goes_on_to_classification(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, admin: Admin
) -> None:
    person, account = admin
    message = process(app_engine, store, account, normal_mail())
    assert state_of(owner_engine, message) == "ready"
    assert verdicts_of(owner_engine, message) == []
    assert classify_jobs(owner_engine, person.tenant_id) == 1


def test_a_support_mail_about_a_refund_an_account_and_money_is_not_stopped(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, admin: Admin
) -> None:
    person, account = admin
    mail = dataclasses.replace(
        normal_mail(),
        subject="Refund on my account",
        body="Please refund Rs 4,000 to my account. Order status please.",
    )
    message = process(app_engine, store, account, mail)
    assert state_of(owner_engine, message) == "ready"
    assert classify_jobs(owner_engine, person.tenant_id) == 1


def test_no_message_text_reaches_logs_audit_jobs_or_the_verdict(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    admin: Admin,
    caplog: pytest.LogCaptureFixture,
) -> None:
    person, account = admin
    mail = stopped_spam()
    with caplog.at_level(logging.DEBUG):
        message = process(app_engine, store, account, mail)
    assert state_of(owner_engine, message) == "spam"
    pieces = [mail.subject, mail.body[:25], mail.from_addr, mail.from_name]
    with owner_engine.connect() as c:
        stored = [
            json.dumps(
                [
                    list(r)
                    for r in c.execute(
                        text(f"select * from {table} where tenant_id = :t"),  # noqa: S608
                        {"t": person.tenant_id},
                    )
                ],
                default=str,
            )
            for table in ("audit_events", "jobs", "spam_verdicts")
        ]
        verdict_row = json.dumps(
            [
                list(r)
                for r in c.execute(
                    text(
                        "select verdict, reason, score, filters from spam_verdicts"
                        " where inbound_message_id = :m"
                    ),
                    {"m": message},
                )
            ],
            default=str,
        )
    for piece in pieces:
        assert piece not in caplog.text
        assert piece not in verdict_row
        for blob in stored:
            assert piece not in blob


def test_the_block_list_still_decides_first(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, admin: Admin
) -> None:
    person, account = admin
    mail = stopped_spam()
    with owner_engine.begin() as c:
        c.execute(
            text(
                "insert into sender_blocklist (tenant_id, pattern, created_by) values (:t, :p, :u)"
            ),
            {
                "t": person.tenant_id,
                "p": mail.from_addr,
                "u": user_of(owner_engine, person.tenant_id),
            },
        )
    message = process(app_engine, store, account, mail)
    assert state_of(owner_engine, message) == "spam"
    assert verdicts_of(owner_engine, message) == [("spam", "spam", ["F4:blocklist"])]


def test_the_header_rules_still_decide_before_the_content_rules(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, admin: Admin
) -> None:
    _, account = admin
    raw = to_eml(stopped_spam()).replace(b"Subject:", b"Auto-Submitted: auto-replied\nSubject:", 1)
    result = ingest(app_engine, store, account, RawMessage("auto", raw, datetime.now(UTC)))
    assert result.message_id is not None
    run_all(app_engine, store)
    assert verdicts_of(owner_engine, result.message_id) == [
        ("automated", "auto_reply", ["F3:auto_reply_header"])
    ]


def test_running_the_job_twice_keeps_one_verdict(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, admin: Admin
) -> None:
    person, account = admin
    message = process(app_engine, store, account, stopped_spam())
    with owner_engine.begin() as c:
        c.execute(
            text("update jobs set status = 'pending' where tenant_id = :t and kind = 'spam_check'"),
            {"t": person.tenant_id},
        )
    run_once(app_engine, {"spam_check": spam_handler(store)})
    assert len(verdicts_of(owner_engine, message)) == 1
    assert state_of(owner_engine, message) == "spam"


def test_a_released_mail_is_not_stopped_again_by_a_later_check(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, admin: Admin
) -> None:
    # Today's release flow (ADR-0007): the verdict gets released_at, the message goes to `ready`
    # and a classify job is queued. A later spam_check job finds state != 'preprocessed' and does
    # nothing, so the content rule never stops it a second time and no second verdict appears.
    person, account = admin
    message = process(app_engine, store, account, stopped_spam())
    with owner_engine.connect() as c:
        verdict_id = c.execute(
            text("select id from spam_verdicts where inbound_message_id = :m"), {"m": message}
        ).scalar_one()
    user = user_of(owner_engine, person.tenant_id)
    with tenant_session(app_engine, person.tenant_id) as session:
        assert release(session, verdict_id, person.tenant_id, user) == "released"
    assert state_of(owner_engine, message) == "ready"
    with owner_engine.begin() as c:
        c.execute(
            text(
                "insert into jobs (tenant_id, kind, payload, dedupe_key) values (:t, 'spam_check',"
                " jsonb_build_object('message_id', cast(:m as text)), :k)"
            ),
            {"t": person.tenant_id, "m": str(message), "k": f"again-{message}"},
        )
    run_once(app_engine, {"spam_check": spam_handler(store)})
    assert state_of(owner_engine, message) == "ready"
    assert len(verdicts_of(owner_engine, message)) == 1
    assert classify_jobs(owner_engine, person.tenant_id) == 1


def test_block_sender_still_works_on_a_content_verdict(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, admin: Admin
) -> None:
    person, account = admin
    mail = stopped_spam()
    message = process(app_engine, store, account, mail)
    with owner_engine.connect() as c:
        verdict_id = c.execute(
            text("select id from spam_verdicts where inbound_message_id = :m"), {"m": message}
        ).scalar_one()
    user = user_of(owner_engine, person.tenant_id)
    with tenant_session(app_engine, person.tenant_id) as session:
        pattern = block_sender(session, verdict_id, "address", person.tenant_id, user)
    assert pattern == mail.from_addr.lower()


def test_a_mail_with_only_one_hit_is_not_stopped_even_with_failed_authentication(
    app_engine: Engine, owner_engine: Engine, store: ObjectStore, admin: Admin
) -> None:
    # F1 only makes mail SUSPECT; a single content hit adds nothing (ADR-0021 point 4).
    person, account = admin
    mail = dataclasses.replace(
        normal_mail(), subject="Order help", body="I want to verify your offer, please reply."
    )
    raw = to_eml(mail).replace(
        b"Subject:",
        b"Authentication-Results: mx.example; spf=fail; dkim=fail; dmarc=fail\nSubject:",
        1,
    )
    result = ingest(app_engine, store, account, RawMessage("a", raw, datetime.now(UTC)))
    assert result.message_id is not None
    run_all(app_engine, store)
    assert state_of(owner_engine, result.message_id) == "ready"
    assert classify_jobs(owner_engine, person.tenant_id) == 1
