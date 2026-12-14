"""Tracing for model calls (ADR-0017).

Every model call is described by a `CallRecord` and handed to one `Tracer`. The record holds
numbers and names only: never a prompt, an email, or an answer. `DbTracer` writes it to the
`llm_calls` table; `PromTracer` counts it for Prometheus. A Langfuse or OpenTelemetry exporter
would be one more class with a `record` method, added to the `MultiTracer`; no caller changes.
Recording must never break the work it describes, so a tracer swallows its own errors.
"""

import json
import logging
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol
from uuid import UUID

from prometheus_client import CollectorRegistry, Counter, Histogram
from pydantic import BaseModel
from sqlalchemy import Engine, text

from zyrox.common.db import tenant_session
from zyrox.llm import CallInfo, LlmClient, LlmOutputInvalid, LlmUnavailable, load

log = logging.getLogger("zyrox.trace")


@dataclass(frozen=True)
class CallStat:
    """One call as the code that made it saw it."""

    prompt_id: str
    prompt_version: int
    latency_ms: int
    tokens_in: int
    tokens_out: int
    result: str  # ok | invalid | unavailable
    error: str | None
    retries: int
    pii: Mapping[str, int] = field(default_factory=dict)  # class name -> items hidden (counts only)


@dataclass(frozen=True)
class CallRecord:
    tenant_id: UUID
    mailbox_type: str
    model: str
    agreement: int | None
    stat: CallStat


class Tracer(Protocol):
    def record(self, call: CallRecord) -> None: ...


def timed_json[T: BaseModel](
    llm: LlmClient,
    stats: list[CallStat] | None,
    prompt_id: str,
    data: dict[str, Any],
    schema: type[T],
    *,
    temperature: float = 0.0,
    known_names: Sequence[str] = (),
) -> tuple[T, CallInfo]:
    """`complete_json_traced`, remembering what the call cost, also when it fails."""
    version = load(prompt_id).version
    started = time.monotonic()
    try:
        answer, info = llm.complete_json_traced(
            prompt_id, data, schema, temperature=temperature, known_names=known_names
        )
    except (LlmOutputInvalid, LlmUnavailable) as error:
        no_model = isinstance(error, LlmUnavailable) and llm.backend.name == "fake"
        if stats is not None and not no_model:  # "no model switched on" is not an error
            took = int((time.monotonic() - started) * 1000)
            result = "invalid" if isinstance(error, LlmOutputInvalid) else "unavailable"
            retries = 1 if isinstance(error, LlmOutputInvalid) else 0
            stats.append(
                CallStat(
                    prompt_id,
                    version,
                    took,
                    0,
                    0,
                    result,
                    type(error).__name__,
                    retries,
                    dict(error.pii),
                )
            )
        raise
    if stats is not None:
        stats.append(
            CallStat(
                prompt_id,
                version,
                info.latency_ms,
                info.prompt_tokens,
                info.completion_tokens,
                "ok",
                None,
                info.attempts - 1,
                dict(info.pii),
            )
        )
    return answer, info


class DbTracer:
    def __init__(self, engine: Engine) -> None:
        self.engine = engine

    def record(self, call: CallRecord) -> None:
        s = call.stat
        try:
            with tenant_session(self.engine, call.tenant_id) as session:
                session.execute(
                    text(
                        "insert into llm_calls (tenant_id, mailbox_type, prompt_id, prompt_version,"
                        " model, latency_ms, tokens_in, tokens_out, agreement, result, error,"
                        " retries, pii_redacted, pii_by_class) values (:t, :mb, :p, :pv, :model,"
                        " :ms, :ti, :to, :ag, :res, :err, :rt, :pn, cast(:pc as jsonb))"
                    ),
                    {
                        "t": call.tenant_id,
                        "mb": call.mailbox_type,
                        "p": s.prompt_id,
                        "pv": s.prompt_version,
                        "model": call.model,
                        "ms": s.latency_ms,
                        "ti": s.tokens_in,
                        "to": s.tokens_out,
                        "ag": call.agreement,
                        "res": s.result,
                        "err": s.error,
                        "rt": s.retries,
                        "pn": sum(s.pii.values()),
                        "pc": json.dumps(dict(s.pii)),
                    },
                )
        except Exception as error:  # tracing must never fail the job
            log.error("trace_write_failed error=%s", type(error).__name__)


class PromTracer:
    """Counts calls in this process for the worker's /metrics."""

    def __init__(self, registry: CollectorRegistry) -> None:
        self.calls = Counter(
            "zyrox_llm_calls_total",
            "Model calls made by this process",
            ["prompt", "mailbox_type", "result"],
            registry=registry,
        )
        self.latency = Histogram(
            "zyrox_llm_call_seconds",
            "Model call latency",
            ["prompt"],
            buckets=(0.5, 1, 2, 4, 8, 16, 32, 64),
            registry=registry,
        )
        self.tokens = Counter(
            "zyrox_llm_tokens_total",
            "Tokens used",
            ["prompt", "direction"],
            registry=registry,
        )

    def record(self, call: CallRecord) -> None:
        s = call.stat
        self.calls.labels(s.prompt_id, call.mailbox_type, s.result).inc()
        self.latency.labels(s.prompt_id).observe(s.latency_ms / 1000)
        self.tokens.labels(s.prompt_id, "in").inc(s.tokens_in)
        self.tokens.labels(s.prompt_id, "out").inc(s.tokens_out)


class MultiTracer:
    def __init__(self, *tracers: Tracer) -> None:
        self.tracers = tracers

    def record(self, call: CallRecord) -> None:
        for tracer in self.tracers:
            try:
                tracer.record(call)
            except Exception as error:
                log.error("tracer_failed error=%s", type(error).__name__)


class _NoTracer:
    def record(self, call: CallRecord) -> None:
        return None


_tracer: Tracer = _NoTracer()


def set_tracer(tracer: Tracer) -> None:
    global _tracer
    _tracer = tracer


def get_tracer() -> Tracer:
    return _tracer


def trace_calls(
    tenant_id: UUID,
    mailbox_type: str,
    model: str,
    agreement: int | None,
    stats: list[CallStat],
) -> None:
    """Hand every call a job made to the tracer."""
    for stat in stats:
        get_tracer().record(CallRecord(tenant_id, mailbox_type, model, agreement, stat))
