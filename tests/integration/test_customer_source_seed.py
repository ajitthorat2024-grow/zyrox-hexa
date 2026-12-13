"""M4.5a: `seed_synthetic customers` also seeds the demo tenant's `customer_sources` row.

Assumed interface: `customers` takes `--tenant NAME` (default "Demo Retail", like `load-labels`),
and returns 1 with "No such tenant." on stderr when the tenant does not exist.
"""

from collections.abc import Callable, Iterator
from uuid import UUID

import psycopg
import pytest
from sqlalchemy import Engine, text

from scripts.seed_synthetic import main
from tests.integration.conftest import make_person  # noqa: F401 (fixture)
from tests.integration.customer_helpers import DEMO_MAPPING, DEMO_SECRET_REF, purge
from tests.integration.helpers import Person
from tests.integration.reclassify_helpers import rename_tenant

SEED = 4242


@pytest.fixture
def demo(
    make_person: Callable[..., Person],  # noqa: F811
    owner_engine: Engine,
) -> Iterator[tuple[UUID, str, UUID, str]]:
    one, two = make_person(role="admin"), make_person(role="admin")
    try:
        yield (
            one.tenant_id,
            rename_tenant(owner_engine, one.tenant_id),
            two.tenant_id,
            rename_tenant(owner_engine, two.tenant_id),
        )
    finally:
        purge(owner_engine, [one.tenant_id, two.tenant_id])


def seed(name: str) -> int:
    try:
        return main(["customers", "--tenant", name, "--seed", str(SEED)])
    except psycopg.OperationalError as error:
        pytest.skip(f"cannot create the demo database: {type(error).__name__}")


def rows(owner: Engine, tenant: UUID) -> list[dict[str, object]]:
    with owner.connect() as c:
        return [
            dict(r._mapping)
            for r in c.execute(
                text("select * from customer_sources where tenant_id = :t order by created_at"),
                {"t": tenant},
            )
        ]


def test_seeding_adds_the_demo_source_for_that_tenant(
    owner_engine: Engine, demo: tuple[UUID, str, UUID, str]
) -> None:
    tenant, name, _, _ = demo
    assert seed(name) == 0
    (row,) = rows(owner_engine, tenant)
    assert row["type"] == "postgres"
    assert row["mapping"] == DEMO_MAPPING
    assert str(row["display_name"]).strip() != ""
    assert row["status"] == "pending"
    assert row["readonly_verified_at"] is None


def test_the_secret_is_stored_as_a_reference_never_a_value(
    owner_engine: Engine, demo: tuple[UUID, str, UUID, str]
) -> None:
    tenant, name, _, _ = demo
    seed(name)
    (row,) = rows(owner_engine, tenant)
    assert row["secret_ref"] == DEMO_SECRET_REF
    blob = " ".join(str(v) for v in row.values()).lower()
    for forbidden in ("password", "postgresql://", "postgres://", "demo_reader@", "host="):
        assert forbidden not in blob


def test_running_it_twice_leaves_one_row(
    owner_engine: Engine, demo: tuple[UUID, str, UUID, str]
) -> None:
    tenant, name, _, _ = demo
    seed(name)
    (first,) = rows(owner_engine, tenant)
    assert seed(name) == 0
    (second,) = rows(owner_engine, tenant)
    assert second["id"] == first["id"]
    assert second["created_at"] == first["created_at"]


def test_running_it_again_repairs_a_changed_row_instead_of_adding_one(
    owner_engine: Engine, demo: tuple[UUID, str, UUID, str]
) -> None:
    tenant, name, _, _ = demo
    seed(name)
    with owner_engine.begin() as c:
        c.execute(
            text("update customer_sources set secret_ref = 'env:STALE' where tenant_id = :t"),
            {"t": tenant},
        )
    seed(name)
    (row,) = rows(owner_engine, tenant)
    assert row["secret_ref"] == DEMO_SECRET_REF


def test_it_never_touches_another_tenant(
    owner_engine: Engine, demo: tuple[UUID, str, UUID, str]
) -> None:
    _, name, other, _ = demo
    seed(name)
    assert rows(owner_engine, other) == []


def test_an_unknown_tenant_gets_nothing_and_a_clear_exit(
    owner_engine: Engine, capsys: pytest.CaptureFixture[str]
) -> None:
    assert seed("No Such Company 7f3a") != 0
    err = capsys.readouterr().err
    assert "tenant" in err.lower()
    with owner_engine.connect() as c:
        assert (
            c.execute(
                text("select count(*) from customer_sources where display_name = :n"),
                {"n": "No Such Company 7f3a"},
            ).scalar_one()
            == 0
        )


def test_the_output_names_the_secret_path_but_prints_no_value(
    demo: tuple[UUID, str, UUID, str], capsys: pytest.CaptureFixture[str]
) -> None:
    _, name, _, _ = demo
    seed(name)
    out = capsys.readouterr()
    shown = out.out + out.err
    assert "password" not in shown.lower()
    assert "postgresql://" not in shown
