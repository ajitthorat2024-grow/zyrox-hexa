"""SYN1a: the seed script's local-only guard and the read-only role, tested without a database."""

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from zyrox.synthetic import customer_db

ROOT = Path(__file__).resolve().parents[2]


def run(*args: str, environment: str | None) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "LLM_MODE": "fake"}
    if environment is None:
        env.pop("ENVIRONMENT", None)
    else:
        env["ENVIRONMENT"] = environment
    return subprocess.run(  # noqa: S603
        [sys.executable, "-m", "scripts.seed_synthetic", *args],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


@pytest.mark.parametrize("environment", ["production", "staging", "prod"])
def test_the_customers_command_refuses_outside_local(environment: str) -> None:
    result = run("customers", environment=environment)
    assert result.returncode != 0
    assert "local" in (result.stdout + result.stderr).lower()


@pytest.mark.parametrize("environment", ["production", "staging"])
def test_the_generate_command_refuses_outside_local(environment: str) -> None:
    assert run("generate", environment=environment).returncode != 0


def test_generate_help_works_and_names_its_options() -> None:
    result = run("generate", "--help", environment="local")
    assert result.returncode == 0
    for option in ("--seed", "--count", "--out"):
        assert option in result.stdout


def test_the_script_has_a_customers_command() -> None:
    result = run("--help", environment="local")
    assert result.returncode == 0
    assert "customers" in result.stdout


def test_the_reader_reference_is_a_secret_path_never_a_dsn() -> None:
    reference = customer_db.reader_dsn_reference()
    # a name the platform's secrets resolver accepts, not a path (ADR-0023)
    assert reference == "file:demo-customers-reader"
    assert "postgresql://" not in reference
    assert "@" not in reference


def test_the_reader_role_is_read_only_by_construction() -> None:
    source = (ROOT / "src" / "zyrox" / "synthetic" / "customer_db.py").read_text(encoding="utf-8")
    lowered = source.lower()
    assert "demo_reader" in lowered
    assert "nosuperuser" in lowered
    assert "default_transaction_read_only" in lowered
    # the reader is granted select and nothing that writes or creates
    grants = re.findall(r"grant\s+([^;]*?)\s+(?:on|to)\b[^;]*demo_reader", lowered, re.S)
    for grant in grants:
        for word in ("insert", "update", "delete", "truncate", "create", "all"):
            assert word not in grant.split(), grant


def test_no_dsn_with_a_password_is_written_in_the_source() -> None:
    source = (ROOT / "src" / "zyrox" / "synthetic" / "customer_db.py").read_text(encoding="utf-8")
    assert not re.search(r"postgres(ql)?(\+\w+)?://\w+:[^@\s{]+@", source)
