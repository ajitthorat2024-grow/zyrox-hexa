from pathlib import Path

from scripts.export_openapi import OUTPUT, render
from zyrox.common.config import Settings

ROOT = Path(__file__).resolve().parents[2]


def test_env_example_lists_every_setting_with_its_default() -> None:
    lines = (ROOT / ".env.example").read_text(encoding="utf-8").splitlines()
    pairs = dict(line.split("=", 1) for line in lines if line and not line.startswith("#"))
    assert set(pairs) == {name.upper() for name in Settings.model_fields}

    from_example = Settings.model_validate({key.lower(): value for key, value in pairs.items()})
    defaults = {name: field.default for name, field in Settings.model_fields.items()}
    assert {name: getattr(from_example, name) for name in defaults} == defaults


def test_committed_openapi_schema_is_up_to_date() -> None:
    assert OUTPUT.read_text(encoding="utf-8") == render(), "run `make openapi`"
