from pathlib import Path

import pytest
from pydantic import ValidationError

from zyrox.common.config import Settings


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Keep a developer's .env and shell variables out of these tests."""
    monkeypatch.chdir(tmp_path)
    for name in Settings.model_fields:
        monkeypatch.delenv(name.upper(), raising=False)


def test_local_defaults_never_call_a_real_model() -> None:
    settings = Settings()
    assert settings.llm_mode == "fake"
    assert settings.send_kill_switch is False


def test_environment_overrides_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SEND_KILL_SWITCH", "true")
    assert Settings().send_kill_switch is True


def test_unknown_llm_mode_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_MODE", "openai")
    with pytest.raises(ValidationError):
        Settings()


def test_database_passwords_are_hidden_in_repr() -> None:
    assert "app:app" not in repr(Settings())
    assert "owner:owner" not in repr(Settings())


def test_app_and_migrations_use_different_database_roles() -> None:
    settings = Settings()
    assert settings.database_url != settings.migration_database_url
