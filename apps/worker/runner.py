"""The worker loop. It has no jobs to run until the queue arrives in M3."""

import logging
import threading

log = logging.getLogger("zyrox.worker")

# Waking up regularly lets Ctrl+C be handled promptly on Windows.
IDLE_WAIT_SECONDS = 0.5


def run(stop: threading.Event) -> None:
    """Idle until `stop` is set."""
    log.info("worker_started")
    while not stop.wait(IDLE_WAIT_SECONDS):
        pass
    log.info("worker_stopped")
