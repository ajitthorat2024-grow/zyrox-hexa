"""PR D1 (.claude/reports/real-stubs-cheap-plan.md): the static connector catalog.

Spec: docs/03-api-contract.md (`GET /connectors/catalog`: static list with type, group,
status "available|soon"). Interface from the plan: `zyrox.connectors.catalog.CATALOG`, a tuple of
frozen items with `type, group, name, description, status`.

Ajit's decision on the plan's open question 1: "available" ONLY for what really works in the repo
today. That is Google Workspace (read-only, draft-only, ADR-0012) and the read-only PostgreSQL
customer connector (src/zyrox/customer/connector.py). Everything else is "soon". The REST entry
is the customer-data REST API, which is not built (src/zyrox/connectors/rest.py is the push-in
mail connector, a different thing). If that decision changes, these tests must change with it.
"""

import dataclasses

import pytest

from zyrox.connectors.catalog import CATALOG

GROUPS_IN_ORDER = ["email", "chat", "customer_data", "alerts"]
AVAILABLE_TODAY = {"google", "postgres"}
# The types POST /channel-accounts will accept (plan acceptance test 1).
CHANNEL_ACCOUNT_TYPES = {"imap_smtp", "ses", "chat_widget", "own_bot"}
MOCK_TYPES = {
    "google",
    "imap_smtp",
    "ses",
    "chat_widget",
    "own_bot",
    "whatsapp",
    "postgres",
    "mysql",
    "sqlserver",
    "rest",
    "csv",
    "slack",
}


def test_every_connector_type_appears_once() -> None:
    types = [item.type for item in CATALOG]
    assert len(types) == len(set(types))


def test_the_list_covers_the_connectors_the_screen_promises() -> None:
    assert {item.type for item in CATALOG} >= MOCK_TYPES


def test_every_channel_account_type_the_api_accepts_is_in_the_catalog() -> None:
    assert {item.type for item in CATALOG} >= CHANNEL_ACCOUNT_TYPES


def test_status_is_only_available_or_soon() -> None:
    assert {item.status for item in CATALOG} <= {"available", "soon"}


def test_only_what_really_works_today_is_marked_available() -> None:
    available = {item.type for item in CATALOG if item.status == "available"}
    assert available == AVAILABLE_TODAY


def test_things_that_are_not_built_are_marked_soon() -> None:
    soon = {item.type for item in CATALOG if item.status == "soon"}
    assert {"mysql", "sqlserver", "rest", "csv", "slack", "whatsapp", "own_bot"} <= soon


def test_every_group_is_known_and_not_empty() -> None:
    groups = {item.group for item in CATALOG}
    assert groups == set(GROUPS_IN_ORDER)


def test_groups_come_in_screen_order() -> None:
    seen: list[str] = []
    for item in CATALOG:
        if item.group not in seen:
            seen.append(item.group)
    assert seen == GROUPS_IN_ORDER
    # a group is contiguous: it never comes back after another group started
    order = [GROUPS_IN_ORDER.index(item.group) for item in CATALOG]
    assert order == sorted(order)


def test_every_entry_has_a_plain_name_and_description() -> None:
    for item in CATALOG:
        assert item.name.strip(), item.type
        assert item.description.strip(), item.type


def test_the_catalog_is_immutable() -> None:
    assert isinstance(CATALOG, tuple)
    with pytest.raises(dataclasses.FrozenInstanceError):
        setattr(CATALOG[0], "status", "available")  # noqa: B010


def test_the_catalog_holds_no_tenant_data_or_secrets() -> None:
    text = " ".join(f"{i.name} {i.description}" for i in CATALOG).lower()
    for word in ("password", "secret", "api_key", "@"):
        assert word not in text
