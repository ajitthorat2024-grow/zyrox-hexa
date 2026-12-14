"""`scripts/enqueue_customer_links.py` is a local development tool: it refuses anywhere else."""

import pytest

from zyrox.common.config import get_settings


@pytest.mark.parametrize("environment", ["staging", "production"])
def test_the_script_refuses_outside_local_and_touches_nothing(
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
    assert script.main(["--tenant", "Demo Retail"]) == 1
    captured = capsys.readouterr()
    assert "local" in captured.err.lower()
    assert captured.out == ""
