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
