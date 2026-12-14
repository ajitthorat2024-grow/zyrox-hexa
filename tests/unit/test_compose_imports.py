"""M5.2b: the compose layer cannot send mail or reach a database (rules 3 and 4).

Reads the source files with `ast`; nothing is imported or run.
"""

import ast
from pathlib import Path

import pytest

COMPOSE = Path(__file__).resolve().parents[2] / "src" / "zyrox" / "compose"
SEND = ("zyrox.effects", "smtplib", "boto3", "botocore", "googleapiclient", "aiosmtplib")
DATABASE = ("sqlalchemy", "psycopg", "zyrox.common.db", "zyrox.customer.connector")


def imported(path: Path) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module)
            names |= {f"{node.module}.{a.name}" for a in node.names}
    return names


def hits(names: set[str], banned: tuple[str, ...]) -> set[str]:
    return {n for n in names for b in banned if n == b or n.startswith(b + ".")}


def test_the_compose_package_has_its_modules() -> None:
    assert (COMPOSE / "templates.py").is_file()
    assert (COMPOSE / "tables.py").is_file()
    assert (COMPOSE / "service.py").is_file()


def test_the_compose_service_imports_nothing_from_effects_or_a_send_client() -> None:
    assert hits(imported(COMPOSE / "service.py"), SEND) == set()


def test_the_compose_service_does_not_import_the_customer_link_service() -> None:
    # customer.service imports COMPOSE_INTENTS from compose.service: the other way would loop
    assert "zyrox.customer.service" not in imported(COMPOSE / "service.py")


def test_the_policy_package_imports_nothing_from_effects_or_a_send_client() -> None:
    for path in sorted((COMPOSE.parent / "policy").glob("*.py")):
        assert hits(imported(path), SEND) == set(), path.name


@pytest.mark.parametrize("name", [p.name for p in sorted(COMPOSE.glob("*.py"))])
def test_no_compose_module_imports_the_effects_layer_or_a_send_client(name: str) -> None:
    assert hits(imported(COMPOSE / name), SEND) == set()


def test_the_decision_tables_do_no_input_or_output() -> None:
    assert hits(imported(COMPOSE / "tables.py"), DATABASE) == set()


def test_the_templates_module_does_no_database_work() -> None:
    assert hits(imported(COMPOSE / "templates.py"), DATABASE) == set()


def test_the_customer_context_only_reads_and_never_sends() -> None:
    path = COMPOSE.parent / "customer" / "context.py"
    assert hits(imported(path), SEND) == set()
