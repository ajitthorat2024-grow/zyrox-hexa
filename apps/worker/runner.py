"""The worker loop: claim jobs, run their handlers, put back the jobs of dead workers."""

import logging
import threading
import time
from collections.abc import Mapping

from sqlalchemy import Engine

from zyrox.queue import Handler, reap, run_once

log = logging.getLogger("zyrox.worker")

# Waking up regularly lets Ctrl+C be handled promptly on Windows.
IDLE_WAIT_SECONDS = 0.5
# After a database error, wait longer so a down database is not hammered.
ERROR_WAIT_SECONDS = 5.0
REAP_EVERY_SECONDS = 60.0


def run(
    stop: threading.Event,
    engine: Engine | None = None,
    handlers: Mapping[str, Handler] | None = None,
) -> None:
    """Work until `stop` is set. With no engine or no handlers it only idles."""
    log.info("worker_started")
    last_reap = float("-inf")
    while not stop.is_set():
        ran = 0
        wait = IDLE_WAIT_SECONDS
        if engine is not None and handlers:
            try:
                if time.monotonic() - last_reap >= REAP_EVERY_SECONDS:
                    reaped = reap(engine)
                    last_reap = time.monotonic()
                    if reaped:
                        log.warning("jobs_reaped count=%s", reaped)
                ran = run_once(engine, handlers)
            except Exception as error:
                log.error("worker_error error=%s", type(error).__name__)
                wait = ERROR_WAIT_SECONDS
        if ran == 0:
            stop.wait(wait)  # idle: sleep, but wake at once when asked to stop
    log.info("worker_stopped")
