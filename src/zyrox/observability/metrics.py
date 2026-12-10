"""Prometheus metrics (ADR-0017): counts and timings only, never mail text.

`DbCollector` reads the whole platform's numbers through the `ops_stats()` database function
(the one cross-tenant read, aggregates only) each time Prometheus scrapes. Both the API and the
worker serve it, behind a bearer token: with no `METRICS_TOKEN` set, /metrics does not exist.
"""

import hmac
import logging
import threading
from collections.abc import Iterable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from prometheus_client import CONTENT_TYPE_LATEST, CollectorRegistry, generate_latest
from prometheus_client.core import CounterMetricFamily, GaugeMetricFamily, Metric
from sqlalchemy import Engine, text

log = logging.getLogger("zyrox.metrics")


class DbCollector:
    def __init__(self, engine: Engine) -> None:
        self.engine = engine

    def collect(self) -> Iterable[Metric]:
        try:
            with self.engine.connect() as connection:
                row = connection.execute(text("select * from ops_stats()")).one()
        except Exception as error:  # a scrape must not crash the process
            log.error("metrics_read_failed error=%s", type(error).__name__)
            return
        for name, doc, value in (
            ("zyrox_classified", "Emails classified", row.classified_total),
            ("zyrox_classified_auto", "Emails settled without a person", row.auto_total),
            ("zyrox_classified_to_person", "Emails sent to a person", row.person_total),
            ("zyrox_corrections", "Topic or intent changes made by people", row.corrections_total),
        ):
            counter = CounterMetricFamily(name, doc)
            counter.add_metric([], float(value))
            yield counter
        gauges: list[tuple[str, str, float | None]] = [
            ("zyrox_queue_depth", "Jobs waiting", row.queue_depth),
            (
                "zyrox_queue_oldest_age_seconds",
                "Age of the oldest waiting job",
                row.queue_oldest_age_seconds,
            ),
            ("zyrox_llm_calls_15m", "Model calls in the last 15 minutes", row.calls_15m),
            ("zyrox_llm_errors_15m", "Failed model calls in the last 15 minutes", row.errors_15m),
            (
                "zyrox_llm_latency_p50_seconds",
                "Median model latency, last 15 minutes",
                None if row.latency_p50_ms is None else row.latency_p50_ms / 1000,
            ),
            (
                "zyrox_llm_latency_p95_seconds",
                "95th percentile model latency, last 15 minutes",
                None if row.latency_p95_ms is None else row.latency_p95_ms / 1000,
            ),
            ("zyrox_eval_accuracy", "Accuracy of the last evaluation (0 to 1)", row.eval_accuracy),
            ("zyrox_eval_labelled", "Labelled emails in the last evaluation", row.eval_labelled),
        ]
        for name, doc, value in gauges:
            if value is None:
                continue
            gauge = GaugeMetricFamily(name, doc)
            gauge.add_metric([], float(value))
            yield gauge


def authorized(header: str | None, token: str) -> bool:
    """True only for `Authorization: Bearer <token>`; no token configured means never."""
    if not token or not header or not header.startswith("Bearer "):
        return False
    return hmac.compare_digest(header[7:].encode(), token.encode())


def render(registry: CollectorRegistry) -> tuple[bytes, str]:
    return generate_latest(registry), CONTENT_TYPE_LATEST


def serve_worker_metrics(
    registry: CollectorRegistry, token: str, port: int, host: str = "127.0.0.1"
) -> ThreadingHTTPServer | None:
    """Serve /metrics from the worker process in a background thread. None when switched off."""
    if not token:
        return None

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if self.path != "/metrics" or not authorized(self.headers.get("Authorization"), token):
                self.send_response(404)
                self.end_headers()
                return
            body, content_type = render(registry)
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: object) -> None:
            return None  # no access log

    server = ThreadingHTTPServer((host, port), Handler)
    threading.Thread(target=server.serve_forever, name="metrics", daemon=True).start()
    log.info("worker_metrics_started port=%d", port)
    return server
