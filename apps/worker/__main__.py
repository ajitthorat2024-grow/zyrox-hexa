"""Worker entry point: `python -m apps.worker`."""

import logging
import signal
import threading
from types import FrameType

from prometheus_client import CollectorRegistry

from apps.worker.handlers import build_handlers
from apps.worker.runner import run
from zyrox.common.config import get_settings
from zyrox.common.db import make_engine
from zyrox.common.storage import ObjectStore
from zyrox.connectors import gmail
from zyrox.connectors.sync import schedule_due
from zyrox.observability import DbTracer, MultiTracer, PromTracer, set_tracer
from zyrox.observability.metrics import DbCollector, serve_worker_metrics
from zyrox.retention import schedule_purges

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")


def main() -> None:
    stop = threading.Event()

    def request_stop(signum: int, frame: FrameType | None) -> None:
        stop.set()

    signal.signal(signal.SIGINT, request_stop)
    signal.signal(signal.SIGTERM, request_stop)
    settings = get_settings()
    store = ObjectStore.from_settings(settings)
    if settings.environment == "local":
        store.ensure_bucket()  # production buckets are made by Terraform, never by the app
    engine = make_engine()
    registry = CollectorRegistry()
    registry.register(DbCollector(engine))
    set_tracer(MultiTracer(DbTracer(engine), PromTracer(registry)))
    server = serve_worker_metrics(
        registry, settings.metrics_token.get_secret_value(), settings.worker_metrics_port
    )
    try:
        run(
            stop,
            engine,
            build_handlers(engine, store),
            every_minute=(schedule_due, gmail.schedule_sync, gmail.schedule_watch, schedule_purges),
        )
    finally:
        if server is not None:
            server.shutdown()
        engine.dispose()


if __name__ == "__main__":
    main()
