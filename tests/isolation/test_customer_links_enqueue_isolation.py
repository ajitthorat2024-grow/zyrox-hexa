# ruff: noqa: F811  (pytest fixtures are imported and then requested by name)
"""The link back-fill script queues only for the tenant it was asked about (rule 1)."""

from collections.abc import Callable

from sqlalchemy import Engine, text

from tests.integration.compose_helpers import (
    World,
    add_mail,
    make_world,  # noqa: F401  (fixture)
)
from tests.integration.conftest import make_person  # noqa: F401  (fixture)
from tests.integration.reclassify_helpers import rename_tenant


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


def test_tenant_a_backfill_never_queues_tenant_b_mail_and_the_reverse(
    owner_engine: Engine, make_world: Callable[[], World]
) -> None:
    from scripts.enqueue_customer_links import main

    a, b = make_world(), make_world()
    name_a, name_b = rename_tenant(owner_engine, a.tenant), rename_tenant(owner_engine, b.tenant)
    mail_a = add_mail(owner_engine, a, link=None)
    mail_b = add_mail(owner_engine, b, link=None)

    assert main(["--tenant", name_a]) == 0
    assert queued(owner_engine, a.tenant) == [str(mail_a)]
    assert queued(owner_engine, b.tenant) == []

    assert main(["--tenant", name_b]) == 0
    assert queued(owner_engine, a.tenant) == [str(mail_a)]
    assert queued(owner_engine, b.tenant) == [str(mail_b)]


def test_a_source_of_another_tenant_does_not_enable_the_backfill(
    owner_engine: Engine, make_world: Callable[[], World]
) -> None:
    """Tenant A has no active source; tenant B's active source must not count for A."""
    from scripts.enqueue_customer_links import main

    a, b = make_world(), make_world()
    name_a = rename_tenant(owner_engine, a.tenant)
    add_mail(owner_engine, a, link=None)
    with owner_engine.begin() as c:
        c.execute(
            text("update customer_sources set status = 'pending' where tenant_id = :t"),
            {"t": a.tenant},
        )
    assert main(["--tenant", name_a]) == 0
    assert queued(owner_engine, a.tenant) == []
    assert queued(owner_engine, b.tenant) == []
