"""Worker entry point: `python -m apps.worker`."""

import logging
import signal
import threading
from types import FrameType

from apps.worker.handlers import HANDLERS
from apps.worker.runner import run
from zyrox.common.db import make_engine

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")


def main() -> None:
    stop = threading.Event()

    def request_stop(signum: int, frame: FrameType | None) -> None:
        stop.set()

    signal.signal(signal.SIGINT, request_stop)
    signal.signal(signal.SIGTERM, request_stop)
    engine = make_engine()
    try:
        run(stop, engine, HANDLERS)
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
