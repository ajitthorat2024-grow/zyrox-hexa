"""M4.5a: the connector's code has no write path and builds SQL only from checked identifiers.

No database. Reads the source text of `zyrox/customer/connector.py` and the migration.
"""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CONNECTOR = ROOT / "src" / "zyrox" / "customer" / "connector.py"
MIGRATION = ROOT / "migrations" / "versions" / "0021_customer_lookup.py"
ADR = ROOT / "docs" / "adr" / "0023-customer-lookup.md"


def source() -> str:
    assert CONNECTOR.is_file(), "src/zyrox/customer/connector.py is not built yet"
    return CONNECTOR.read_text(encoding="utf-8")


def test_the_connector_has_no_statement_that_writes_or_changes_the_client_system() -> None:
    code = source().lower()
    for pattern in (
        r"insert\s+into",
        r"update\s+[\w\"{}.]+\s+set",
        r"delete\s+from",
        r"truncate\s",
        r"drop\s+(table|schema|database|role)",
        r"alter\s+(table|role|database)",
        r"create\s+(table|role|schema|index)",
        r"\bgrant\s",
    ):
        assert not re.search(pattern, code), pattern


def test_values_are_bind_parameters_never_pasted_into_sql() -> None:
    code = source()
    assert "psycopg" in code
    assert "Identifier" in code
    # no f-string or % or .format() building a query out of a value
    assert not re.search(r"execute\(\s*f[\"']", code)
    assert not re.search(r"execute\([^)]*%\s*\(", code)


def test_the_session_is_opened_read_only_with_a_timeout() -> None:
    code = source().lower()
    assert "default_transaction_read_only" in code
    assert "statement_timeout" in code
    assert "connect_timeout" in code


def test_the_connector_never_stores_a_password_in_the_source() -> None:
    assert not re.search(r"postgres(ql)?(\+\w+)?://\w+:[^@\s{]+@", source())


def test_the_connector_does_not_log_customer_values() -> None:
    code = source()
    for line in code.splitlines():
        if re.search(r"\b(log|logger|logging)\b\s*\.", line) or "print(" in line:
            assert not re.search(r"\b(email|phone|name|amount|total|value|dsn|password)\b", line), (
                line
            )


def test_the_migration_is_numbered_0021_and_enables_row_level_security_on_both_tables() -> None:
    assert MIGRATION.is_file(), "migration 0021_customer_lookup.py is not built yet"
    code = MIGRATION.read_text(encoding="utf-8").lower()
    for table in ("customer_sources", "customer_links"):
        assert f"alter table {table} enable row level security" in code
        assert f"create policy tenant_isolation on {table}" in code
    assert "on delete cascade" in code
    assert "drop table" in code  # downgrade


def test_the_adr_for_customer_lookup_exists_and_records_the_decisions() -> None:
    assert ADR.is_file(), "docs/adr/0023-customer-lookup.md is not written yet"
    text = ADR.read_text(encoding="utf-8").lower()
    for phrase in ("customer_sources", "customer_links", "read-only", "5-minute", "g6a"):
        assert phrase in text, phrase


@pytest.mark.parametrize("name", ["customer_sources", "customer_links"])
def test_both_new_tables_have_an_isolation_test(name: str) -> None:
    assert (ROOT / "tests" / "isolation" / f"test_{name}_isolation.py").is_file()
