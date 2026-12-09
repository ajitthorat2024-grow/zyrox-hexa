import logging
import threading

import pytest

from apps.worker.runner import run


def test_worker_stops_when_asked(caplog: pytest.LogCaptureFixture) -> None:
    stop = threading.Event()
    stop.set()
    with caplog.at_level(logging.INFO, logger="zyrox.worker"):
        run(stop)
    assert [record.message for record in caplog.records] == ["worker_started", "worker_stopped"]


def test_worker_runs_its_once_a_minute_jobs_and_survives_one_that_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from unittest.mock import MagicMock

    from apps.worker import runner

    stop = threading.Event()
    seen: list[object] = []

    def broken(engine: object) -> None:
        raise RuntimeError("one bad job must not stop the worker")

    def good(engine: object) -> None:
        seen.append(engine)
        stop.set()

    monkeypatch.setattr(runner, "reap", lambda engine: 0)
    monkeypatch.setattr(runner, "run_once", lambda engine, handlers: 0)
    engine = MagicMock()
    runner.run(stop, engine, {"x": MagicMock()}, every_minute=(broken, good))
    assert seen == [engine]  # `good` still ran, after `broken` raised
