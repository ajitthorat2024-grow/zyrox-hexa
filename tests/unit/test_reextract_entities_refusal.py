"""`scripts/reextract_entities.py` is a local development tool: it refuses anywhere else.

Assumed interface (like `scripts/respam.py`): module-level `get_settings` and `open_store`;
`main(argv) -> int`; `--tenant NAME [--dry-run] [--reset-none-links]`.
"""

from typing import Any

import pytest

from zyrox.common.config import get_settings


@pytest.mark.parametrize("environment", ["staging", "production"])
def test_the_script_refuses_outside_local_and_touches_nothing(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], environment: str
) -> None:
    import scripts.reextract_entities as script

    other = get_settings().model_copy(update={"environment": environment})
    monkeypatch.setattr(script, "get_settings", lambda: other)

    def no_database(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("the script must refuse before it opens anything")

    for name in ("create_engine", "make_engine", "open_store"):
        monkeypatch.setattr(script, name, no_database, raising=False)
    assert script.main(["--tenant", "Demo Retail", "--reset-none-links"]) == 1
    captured = capsys.readouterr()
    assert "local" in captured.err.lower()
    assert captured.out == ""


def test_the_script_never_imports_the_model_client() -> None:
    import scripts.reextract_entities as script

    source = open(script.__file__, encoding="utf-8").read()  # noqa: SIM115
    assert "zyrox.llm" not in source
