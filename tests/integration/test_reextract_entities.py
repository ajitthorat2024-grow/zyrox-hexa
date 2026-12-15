"""`scripts/reextract_entities.py`: re-read order ids from stored mail text, regex only, local only.

Assumed interface (like `scripts/respam.py`): module-level `get_settings` and `open_store() ->
ObjectStore` (tests replace them); `main(argv) -> int` with `--tenant NAME [--dry-run]
[--reset-none-links]`. The stored text is the preprocess document (`{"reply": body}`) at
`inbound_messages.text_ref`. Prints counts only ("scanned N", "changed N", "links reset N").
Only `classifications.entities` changes; entities that are not `order_id` or `amount` are kept; the
topic, intent, confidence and human corrections are never touched. Invented data only.
"""

import json
import re
from collections.abc import Callable, Iterator
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Engine, text

from tests.integration.compose_helpers import add_classification
from tests.integration.conftest import make_person  # noqa: F401 (fixture)
from tests.integration.customer_helpers import add_link, add_source, purge
from tests.integration.fast_helpers import add_account, add_message, label, user_of
from tests.integration.helpers import Person
from tests.integration.reclassify_helpers import rename_tenant
from zyrox.common.storage import ObjectStore

OLD_CUT = [{"type": "order_id", "value": "ZR-2026"}]
FULL = {"type": "order_id", "value": "ZR-2026-001001"}
BODY = "Hello, order ZR-2026-001001 arrived late. Please check."
SENDER = "quimby.test@mail-7.example"


class Tenant:
    def __init__(self, person: Person, name: str) -> None:
        self.id = person.tenant_id
        self.name = name
        self.person = person


@pytest.fixture
def two(
    make_person: Callable[..., Person],  # noqa: F811
    owner_engine: Engine,
) -> Iterator[tuple[Tenant, Tenant]]:
    one, other = make_person(role="admin"), make_person(role="admin")
    a = Tenant(one, rename_tenant(owner_engine, one.tenant_id))
    b = Tenant(other, rename_tenant(owner_engine, other.tenant_id))
    try:
        yield a, b
    finally:
        tenants = [a.id, b.id]
        with owner_engine.begin() as c:
            for tenant in tenants:
                for table in ("customer_links", "corrections", "classifications"):
                    c.execute(text(f"delete from {table} where tenant_id = :t"), {"t": tenant})  # noqa: S608
        purge(owner_engine, tenants)


def mail(
    owner: Engine,
    store: ObjectStore,
    tenant: Tenant,
    *,
    body: str | None = BODY,
    entities: list[dict[str, str]] | None = None,
    account: UUID | None = None,
) -> UUID:
    message = add_message(owner, tenant.id, account or add_account(owner, tenant.id))
    with owner.begin() as c:
        c.execute(
            text("update inbound_messages set from_addr = :a where id = :m"),
            {"a": SENDER, "m": message},
        )
    if body is not None:
        key = f"text/{tenant.id}/{uuid4().hex}.json"
        store.put(key, json.dumps({"reply": body}).encode(), "application/json")
        with owner.begin() as c:
            c.execute(
                text("update inbound_messages set text_ref = :k where id = :m"),
                {"k": key, "m": message},
            )
    add_classification(
        owner, tenant.id, message, entities=entities if entities is not None else OLD_CUT
    )
    return message


def entities_of(owner: Engine, message: UUID) -> list[dict[str, str]]:
    with owner.connect() as c:
        value = c.execute(
            text("select entities from classifications where inbound_message_id = :m"),
            {"m": message},
        ).scalar_one()
    return list(value)


def classification_row(owner: Engine, message: UUID) -> dict[str, Any]:
    """Every column except `entities`, as stored."""
    with owner.connect() as c:
        value = c.execute(
            text(
                "select to_jsonb(c) - 'entities' from classifications c"
                " where inbound_message_id = :m"
            ),
            {"m": message},
        ).scalar_one()
    return dict(value)


def link_methods(owner: Engine, tenant: UUID) -> list[str]:
    with owner.connect() as c:
        return sorted(
            str(r[0])
            for r in c.execute(
                text("select match_method from customer_links where tenant_id = :t"), {"t": tenant}
            )
        )


def run(monkeypatch: pytest.MonkeyPatch, store: ObjectStore, tenant: Tenant, *flags: str) -> int:
    import scripts.reextract_entities as tool

    monkeypatch.setattr(tool, "open_store", lambda: store)
    return int(tool.main(["--tenant", tenant.name, *flags]))


def test_a_cut_order_id_is_replaced_by_the_whole_one(
    owner_engine: Engine,
    store: ObjectStore,
    two: tuple[Tenant, Tenant],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    a, _ = two
    message = mail(owner_engine, store, a)
    assert run(monkeypatch, store, a) == 0
    assert entities_of(owner_engine, message) == [FULL]


def test_entities_that_are_not_order_ids_or_amounts_are_kept(
    owner_engine: Engine,
    store: ObjectStore,
    two: tuple[Tenant, Tenant],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    a, _ = two
    keep = {"type": "product", "value": "Invented Widget"}
    message = mail(owner_engine, store, a, entities=[keep, *OLD_CUT])
    assert run(monkeypatch, store, a) == 0
    after = entities_of(owner_engine, message)
    assert keep in after
    assert FULL in after
    assert OLD_CUT[0] not in after


def test_a_new_amount_in_the_text_is_added_and_an_old_one_that_is_gone_is_dropped(
    owner_engine: Engine,
    store: ObjectStore,
    two: tuple[Tenant, Tenant],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    a, _ = two
    message = mail(
        owner_engine,
        store,
        a,
        body="Order ZR-2026-001001, refund Rs. 1,299.50 please",
        entities=[{"type": "amount", "value": "99999"}],
    )
    assert run(monkeypatch, store, a) == 0
    after = entities_of(owner_engine, message)
    assert {"type": "amount", "value": "1299.50"} in after
    assert FULL in after
    assert {"type": "amount", "value": "99999"} not in after


def test_only_the_entities_column_changes(
    owner_engine: Engine,
    store: ObjectStore,
    two: tuple[Tenant, Tenant],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    a, _ = two
    message = mail(owner_engine, store, a)
    before = classification_row(owner_engine, message)
    assert run(monkeypatch, store, a) == 0
    assert classification_row(owner_engine, message) == before


def test_a_persons_correction_and_the_label_it_made_are_left_alone(
    owner_engine: Engine,
    store: ObjectStore,
    two: tuple[Tenant, Tenant],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    a, _ = two
    account = add_account(owner_engine, a.id)
    message = add_message(owner_engine, a.id, account)
    label(owner_engine, a.id, user_of(owner_engine, a.id), message, "Refunds")
    key = f"text/{a.id}/{uuid4().hex}.json"
    store.put(key, json.dumps({"reply": BODY}).encode(), "application/json")
    with owner_engine.begin() as c:
        c.execute(
            text("update inbound_messages set text_ref = :k where id = :m"),
            {"k": key, "m": message},
        )
        c.execute(
            text(
                "update classifications set entities = cast(:e as jsonb)"
                " where inbound_message_id = :m"
            ),
            {"e": json.dumps(OLD_CUT), "m": message},
        )
    with owner_engine.connect() as c:
        corrections_before = c.execute(
            text("select * from corrections where inbound_message_id = :m"), {"m": message}
        ).all()
    row_before = classification_row(owner_engine, message)
    assert run(monkeypatch, store, a) == 0
    assert entities_of(owner_engine, message) == [FULL]
    with owner_engine.connect() as c:
        corrections_after = c.execute(
            text("select * from corrections where inbound_message_id = :m"), {"m": message}
        ).all()
    assert corrections_after == corrections_before
    assert len(corrections_after) == 1
    assert classification_row(owner_engine, message) == row_before


def test_mail_with_no_stored_text_is_skipped_and_left_as_it_was(
    owner_engine: Engine,
    store: ObjectStore,
    two: tuple[Tenant, Tenant],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    a, _ = two
    message = mail(owner_engine, store, a, body=None)
    assert run(monkeypatch, store, a) == 0
    assert entities_of(owner_engine, message) == OLD_CUT


def test_dry_run_counts_but_writes_nothing(
    owner_engine: Engine,
    store: ObjectStore,
    two: tuple[Tenant, Tenant],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    a, _ = two
    message = mail(owner_engine, store, a)
    add_link(
        owner_engine,
        a.id,
        message,
        add_source(owner_engine, a.id, name="Invented system"),
        method="none",
        ref=None,
        verified=False,
    )
    assert run(monkeypatch, store, a, "--dry-run", "--reset-none-links") == 0
    out = capsys.readouterr().out
    assert re.search(r"changed\D*1", out)
    assert entities_of(owner_engine, message) == OLD_CUT
    assert link_methods(owner_engine, a.id) == ["none"]


def test_running_it_twice_changes_nothing_the_second_time(
    owner_engine: Engine,
    store: ObjectStore,
    two: tuple[Tenant, Tenant],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    a, _ = two
    message = mail(owner_engine, store, a)
    assert run(monkeypatch, store, a) == 0
    assert re.search(r"changed\D*1", capsys.readouterr().out)
    first = entities_of(owner_engine, message)
    assert run(monkeypatch, store, a) == 0
    assert re.search(r"changed\D*0", capsys.readouterr().out)
    assert entities_of(owner_engine, message) == first == [FULL]


def test_reset_none_links_removes_only_the_useless_links(
    owner_engine: Engine,
    store: ObjectStore,
    two: tuple[Tenant, Tenant],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    a, _ = two
    source = add_source(owner_engine, a.id, name="Invented system")
    for method in ("none", "email", "order_id", "phone", "none"):
        message = mail(owner_engine, store, a)
        add_link(
            owner_engine,
            a.id,
            message,
            source,
            method=method,
            ref=None if method == "none" else "C91001",
            verified=method != "none",
        )
    assert link_methods(owner_engine, a.id).count("none") == 2
    assert run(monkeypatch, store, a, "--reset-none-links") == 0
    assert link_methods(owner_engine, a.id) == ["email", "order_id", "phone"]
    assert re.search(r"links reset\D*2", capsys.readouterr().out)


def test_the_links_are_kept_when_the_flag_is_not_given(
    owner_engine: Engine,
    store: ObjectStore,
    two: tuple[Tenant, Tenant],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    a, _ = two
    message = mail(owner_engine, store, a)
    add_link(
        owner_engine,
        a.id,
        message,
        add_source(owner_engine, a.id, name="Invented system"),
        method="none",
        ref=None,
        verified=False,
    )
    assert run(monkeypatch, store, a) == 0
    assert link_methods(owner_engine, a.id) == ["none"]


def test_another_tenants_entities_and_links_are_never_touched(
    owner_engine: Engine,
    store: ObjectStore,
    two: tuple[Tenant, Tenant],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    a, b = two
    mail(owner_engine, store, a)
    theirs = mail(owner_engine, store, b)
    add_link(
        owner_engine,
        b.id,
        theirs,
        add_source(owner_engine, b.id, name="Invented system"),
        method="none",
        ref=None,
        verified=False,
    )
    assert run(monkeypatch, store, a, "--reset-none-links") == 0
    assert entities_of(owner_engine, theirs) == OLD_CUT
    assert link_methods(owner_engine, b.id) == ["none"]


def test_only_counts_are_printed_never_mail_text_ids_or_addresses(
    owner_engine: Engine,
    store: ObjectStore,
    two: tuple[Tenant, Tenant],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    a, _ = two
    message = mail(owner_engine, store, a)
    assert run(monkeypatch, store, a) == 0
    captured = capsys.readouterr()
    shown = captured.out + captured.err + caplog.text
    assert re.search(r"scanned\D*1", shown)
    for secret in ("ZR-2026", "arrived late", SENDER, "@", str(message), "Please check"):
        assert secret not in shown


def test_no_model_call_is_made(
    owner_engine: Engine,
    store: ObjectStore,
    two: tuple[Tenant, Tenant],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    a, _ = two
    mail(owner_engine, store, a)

    def no_llm(*args: object, **kwargs: object) -> None:
        raise AssertionError("re-extracting entities must not call a model")

    import zyrox.llm.client as client

    for name in ("complete", "chat", "generate"):
        if hasattr(client.LlmClient, name):
            monkeypatch.setattr(client.LlmClient, name, no_llm)
    assert run(monkeypatch, store, a) == 0
    with owner_engine.connect() as c:
        calls = c.execute(
            text("select count(*) from llm_calls where tenant_id = :t"), {"t": a.id}
        ).scalar_one()
    assert calls == 0


def test_an_unknown_tenant_gets_a_clear_message_and_exit_one(
    owner_engine: Engine,
    store: ObjectStore,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    import scripts.reextract_entities as tool

    monkeypatch.setattr(tool, "open_store", lambda: store)
    assert tool.main(["--tenant", "No Such Tenant Zz"]) == 1
    assert "No such tenant" in capsys.readouterr().err
