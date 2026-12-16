# ruff: noqa: F811  (pytest fixtures are imported and then requested by name)
"""Demo customers that match the mail senders: the database load, the resolver, the seed script
and `--reset-unverified`. Invented `*.example` addresses only; no counts or lines carry an address.
"""

from collections.abc import Callable, Iterator

import psycopg
import pytest
from sqlalchemy import Engine, text

from scripts import pg_admin
from tests.integration.compose_helpers import World, add_mail, make_world  # noqa: F401  (fixture)
from tests.integration.conftest import make_person  # noqa: F401  (fixture)
from tests.integration.reclassify_helpers import rename_tenant
from zyrox.classify.entities import Entity
from zyrox.common.config import get_settings
from zyrox.common.storage import ObjectStore
from zyrox.customer.connector import Mapping, PostgresConnector
from zyrox.customer.resolver import resolve
from zyrox.synthetic import customer_db
from zyrox.synthetic.world import SenderOverlay, build_world

SEED = 4242
SENDER = "overlay.sender.one@match-1.example"
QUIET = "overlay.sender.two@match-1.example"
UNKNOWN = "nobody.at.all@match-9.example"
OUTSIDE = "someone@corp.alt"


def admin_dsn() -> str:
    from sqlalchemy.engine import make_url

    url = make_url(get_settings().migration_database_url.get_secret_value())
    return pg_admin.conninfo(url.host or "127.0.0.1", url.port or 5432, "postgres")


def reader() -> str:
    return customer_db.secret_path().read_text(encoding="utf-8").strip()


def rows(table: str) -> int:
    with psycopg.connect(reader()) as db:
        row = db.execute(f"select count(*) from retail.{table}").fetchone()  # noqa: S608
    assert row is not None
    return int(row[0])


def connector() -> PostgresConnector:
    return PostgresConnector(
        customer_db.reader_dsn_reference(), Mapping.model_validate(customer_db.DEMO_MAPPING)
    )


@pytest.fixture(scope="module")
def moved_id() -> str:
    return build_world(seed=SEED).orders[5].order_id


@pytest.fixture(scope="module")
def overlay(owner_engine: Engine, moved_id: str) -> Iterator[SenderOverlay]:
    senders = {SENDER: [moved_id, "ZR-2026-999999"], QUIET: [], OUTSIDE: []}
    try:
        result = customer_db.create_demo_customers(admin_dsn(), seed=SEED, senders=senders)
    except psycopg.OperationalError as error:
        pytest.skip(f"cannot create the demo database: {type(error).__name__}")
    yield result
    customer_db.create_demo_customers(admin_dsn(), seed=SEED)  # leave the plain demo world


def test_create_demo_customers_returns_the_overlay_counts(overlay: SenderOverlay) -> None:
    assert overlay.customers == 2
    assert overlay.orders_moved == 1
    assert overlay.skipped_not_reserved == 1


def test_loading_the_same_senders_twice_leaves_the_same_rows(
    overlay: SenderOverlay, moved_id: str
) -> None:
    before = (rows("customers"), rows("orders"), rows("refunds"))
    again = customer_db.create_demo_customers(
        admin_dsn(), seed=SEED, senders={SENDER: [moved_id], QUIET: [], OUTSIDE: []}
    )
    assert (rows("customers"), rows("orders"), rows("refunds")) == before
    assert again == overlay
    world = build_world(seed=SEED)
    assert before == (len(world.customers) + 2, len(world.orders), len(world.refunds))


def test_the_sender_is_one_record_and_owns_the_moved_order(
    overlay: SenderOverlay, moved_id: str
) -> None:
    found = connector().find_by_email(SENDER)
    assert len(found) == 1
    owner = connector().find_by_order(moved_id)
    assert owner is not None
    assert owner[0].ref == found[0].ref


def test_a_non_reserved_sender_is_never_copied_into_the_customer_database(
    overlay: SenderOverlay,
) -> None:
    with psycopg.connect(reader()) as db:
        hit = db.execute(
            "select count(*) from retail.customers where email = %s", (OUTSIDE,)
        ).fetchone()
    assert hit == (0,)


def test_resolve_with_a_sender_in_the_overlay_is_a_verified_email_match(
    overlay: SenderOverlay,
) -> None:
    match = resolve(connector(), sender_email=SENDER.upper(), entities=[], body="")
    assert match.method == "email"
    assert match.owner_verified is True


def test_resolve_with_an_unknown_example_sender_falls_back_as_before(
    overlay: SenderOverlay, moved_id: str
) -> None:
    by_order = resolve(
        connector(),
        sender_email=UNKNOWN,
        entities=[Entity(type="order_id", value=moved_id)],
        body="",
    )
    assert (by_order.method, by_order.owner_verified) == ("order_id", False)
    nothing = resolve(connector(), sender_email=UNKNOWN, entities=[], body="")
    assert (nothing.method, nothing.owner_verified, nothing.ref) == ("none", False, None)


# ---- --reset-unverified ---------------------------------------------------------------------


def link_state(owner: Engine, tenant: object) -> dict[str, int]:
    with owner.connect() as c:
        rows_ = c.execute(
            text(
                "select owner_verified, count(*) from customer_links where tenant_id = :t"
                " group by 1"
            ),
            {"t": tenant},
        ).all()
    return {("verified" if v else "unverified"): n for v, n in rows_}


def queued(owner: Engine, tenant: object) -> list[str]:
    with owner.connect() as c:
        return [
            str(r[0])
            for r in c.execute(
                text(
                    "select payload->>'message_id' from jobs"
                    " where tenant_id = :t and kind = 'customer_link'"
                ),
                {"t": tenant},
            )
        ]


def test_reset_unverified_deletes_only_unverified_links_and_requeues_them(
    owner_engine: Engine,
    make_world: Callable[[], World],
    capsys: pytest.CaptureFixture[str],
) -> None:
    from scripts.enqueue_customer_links import main

    w = make_world()
    name = rename_tenant(owner_engine, w.tenant)
    kept = add_mail(owner_engine, w, link=("email", "C91001", True))
    redo_one = add_mail(owner_engine, w, link=("order_id", "C91001", False))
    redo_two = add_mail(owner_engine, w, link=("none", None, False))
    fresh = add_mail(owner_engine, w, link=None)

    assert main(["--tenant", name, "--reset-unverified"]) == 0
    out = capsys.readouterr().out
    assert "@" not in out
    assert link_state(owner_engine, w.tenant) == {"verified": 1}
    assert sorted(queued(owner_engine, w.tenant)) == sorted(
        str(m) for m in (redo_one, redo_two, fresh)
    )
    assert str(kept) not in queued(owner_engine, w.tenant)

    # a second run deletes nothing more and queues nothing new (dedupe)
    assert main(["--tenant", name, "--reset-unverified"]) == 0
    assert len(queued(owner_engine, w.tenant)) == 3
    assert link_state(owner_engine, w.tenant) == {"verified": 1}


def test_reset_unverified_writes_one_system_event_with_a_count_and_no_text(
    owner_engine: Engine, make_world: Callable[[], World]
) -> None:
    from scripts.enqueue_customer_links import main

    w = make_world()
    name = rename_tenant(owner_engine, w.tenant)
    add_mail(owner_engine, w, link=("order_id", "C91001", False))
    add_mail(owner_engine, w, link=("none", None, False))
    assert main(["--tenant", name, "--reset-unverified"]) == 0
    with owner_engine.connect() as c:
        events = c.execute(
            text(
                "select actor_kind, detail::text from audit_events"
                " where tenant_id = :t and action = 'customer.links_reset'"
            ),
            {"t": w.tenant},
        ).all()
    assert len(events) == 1
    assert events[0][0] == "system"
    assert "2" in events[0][1]
    assert "@" not in events[0][1]


def test_without_the_flag_links_are_left_alone(
    owner_engine: Engine, make_world: Callable[[], World]
) -> None:
    from scripts.enqueue_customer_links import main

    w = make_world()
    name = rename_tenant(owner_engine, w.tenant)
    add_mail(owner_engine, w, link=("none", None, False))
    assert main(["--tenant", name]) == 0
    assert link_state(owner_engine, w.tenant) == {"unverified": 1}
    with owner_engine.connect() as c:
        events = c.execute(
            text("select count(*) from audit_events where tenant_id = :t and action = :a"),
            {"t": w.tenant, "a": "customer.links_reset"},
        ).scalar_one()
    assert events == 0


# ---- seed_synthetic customers --match-mail --------------------------------------------------


def test_sender_orders_reads_addresses_and_entities_for_one_tenant(
    owner_engine: Engine, make_world: Callable[[], World]
) -> None:
    from scripts.seed_synthetic import _sender_orders

    a, b = make_world(), make_world()
    add_mail(
        owner_engine,
        a,
        sender="Mixed.Case@Box-1.example",
        link=None,
        entities=[{"type": "order_id", "value": "ZR-2026-001001"}],
    )
    add_mail(owner_engine, b, sender="other.tenant@box-2.example", link=None)
    found = _sender_orders(a.tenant)
    assert found == {"mixed.case@box-1.example": ["ZR-2026-001001"]}


def test_match_mail_prints_counts_only_and_hands_the_senders_to_the_loader(
    owner_engine: Engine,
    make_world: Callable[[], World],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    import scripts.seed_synthetic as script

    w = make_world()
    name = rename_tenant(owner_engine, w.tenant)
    add_mail(owner_engine, w, sender="seen.one@box-1.example", link=None)
    add_mail(owner_engine, w, sender="seen.two@corp.alt", link=None)
    handed: dict[str, object] = {}

    def fake_create(
        dsn: str, seed: int = 0, fresh_demo: bool = False, senders: object = None
    ) -> SenderOverlay:
        handed["senders"] = senders
        return SenderOverlay(
            customers=1, orders_moved=0, skipped_not_reserved=1, skipped_already_customer=0
        )

    monkeypatch.setattr(customer_db, "create_demo_customers", fake_create)
    monkeypatch.setattr(script, "_seed_customer_source", lambda tenant: None, raising=False)
    monkeypatch.setattr(script, "_verify_customer_source", lambda tenant: True, raising=False)
    assert script.main(["customers", "--tenant", name, "--match-mail", "--fresh-demo"]) == 0
    out = capsys.readouterr()
    assert "@" not in out.out + out.err
    assert "corp.alt" not in out.out + out.err
    assert "senders matched: 1" in out.out
    assert "skipped (not reserved): 1" in out.out
    assert isinstance(handed["senders"], dict)
    assert set(handed["senders"]) == {"seen.one@box-1.example", "seen.two@corp.alt"}


def test_matched_refund_reaches_a_draft_without_sending(
    owner_engine: Engine,
    app_engine: Engine,
    make_world: Callable[[], World],
    store: ObjectStore,
    overlay: SenderOverlay,
) -> None:
    from scripts import enqueue_customer_links, seed_synthetic
    from tests.integration.compose_helpers import drafts, outbox_count, review_items
    from tests.integration.test_classify_defer import claim_mine
    from zyrox.compose.service import make_handler as compose
    from zyrox.customer.service import make_handler as link
    from zyrox.queue import process

    w = make_world()
    name = rename_tenant(owner_engine, w.tenant)
    # Reuse the fixture's single source so the seed command configures the real connector.
    with owner_engine.begin() as db:
        db.execute(
            text("update customer_sources set display_name = :name where id = :id"),
            {"name": customer_db.DISPLAY_NAME, "id": w.source},
        )
    refund = next(r for r in build_world(seed=SEED).refunds if r.status != "rejected")
    add_mail(
        owner_engine,
        w,
        sender=SENDER,
        link=("none", None, False),
        entities=[{"type": "order_id", "value": refund.order_id}],
    )
    args = ["customers", "--tenant", name, "--seed", str(SEED), "--match-mail", "--fresh-demo"]
    assert seed_synthetic.main(args) == 0
    assert enqueue_customer_links.main(["--tenant", name, "--reset-unverified"]) == 0
    handlers = {"customer_link": link(app_engine, store), "compose": compose(app_engine)}
    for kind in ("customer_link", "compose"):
        job = claim_mine(owner_engine, w.tenant, kind)
        assert process(app_engine, job, handlers) == "done"
    assert link_state(owner_engine, w.tenant) == {"verified": 1}
    assert [r.reason_code for r in review_items(owner_engine, w.tenant)] == ["within_policy"]
    assert len(drafts(owner_engine, w.tenant)) == 1
    assert outbox_count(owner_engine, w.tenant) == 0
