"""The two new local-only flags refuse outside local and touch nothing (plan test 12)."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from zyrox.common.config import get_settings

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("environment", ["staging", "production"])
def test_reset_unverified_refuses_outside_local_before_opening_the_database(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    environment: str,
) -> None:
    import scripts.enqueue_customer_links as script

    other = get_settings().model_copy(update={"environment": environment})
    monkeypatch.setattr(script, "get_settings", lambda: other)

    def no_database(*args: object, **kwargs: object) -> None:
        raise AssertionError("the script must refuse before it opens the database")

    monkeypatch.setattr(script, "create_engine", no_database, raising=False)
    monkeypatch.setattr(script, "make_engine", no_database, raising=False)
    assert script.main(["--tenant", "Demo Retail", "--reset-unverified"]) == 1
    captured = capsys.readouterr()
    assert "local" in captured.err.lower()
    assert captured.out == ""


@pytest.mark.parametrize("environment", ["production", "staging"])
def test_match_mail_refuses_outside_local(environment: str) -> None:
    env = {**os.environ, "LLM_MODE": "fake", "ENVIRONMENT": environment}
    result = subprocess.run(
        [sys.executable, "-m", "scripts.seed_synthetic", "customers", "--match-mail"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode != 0
    assert "unrecognized" not in result.stderr  # the flag exists; it is the guard that refuses
    assert "local" in (result.stdout + result.stderr).lower()


def test_the_customers_command_lists_the_match_mail_flag() -> None:
    env = {**os.environ, "LLM_MODE": "fake", "ENVIRONMENT": "local"}
    result = subprocess.run(
        [sys.executable, "-m", "scripts.seed_synthetic", "customers", "--help"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0
    assert "--match-mail" in result.stdout
