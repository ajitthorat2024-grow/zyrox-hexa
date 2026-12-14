# ADR-0017: Lightweight AI observability

Status: accepted (2026-12-10). Follows ADR-0011 (LLM client), ADR-0013, ADR-0016.

## Context
The classifier and the assistant now make several model calls per email, on a local model, on a
laptop that is already short of memory. We need to see speed, failures, the auto versus
to-a-person split, corrections and accuracy, without sending mail text anywhere and without a heavy
stack.

## Decisions
1. **One tracing interface.** Every model call becomes a `CallRecord` (tenant, mailbox type, prompt id
   and version, model, latency, tokens in and out, agreement, result, error class, retries) handed
   to a `Tracer`. Callers never talk to a store. Today: `DbTracer` (the `llm_calls` table) and
   `PromTracer` (in-process counters), joined by `MultiTracer`. Langfuse or OpenTelemetry later
   means one more class with a `record` method; no caller changes. A tracer swallows its own errors:
   recording never fails a job.
2. **No mail text, ever.** `llm_calls` has no column that can hold a prompt, an email or an answer;
   a test asserts the set of text columns. `error` is an exception class name. "No model switched on"
   (fake mode) is not recorded as an error.
3. **Retention.** `llm_calls` rows are deleted by the daily purge after the tenant's retention days
   (90 by default), in the same run as the mail (ADR-0010).
4. **Metrics.** `/metrics` on the API and on the worker (port 9102) under a bearer token
   (`METRICS_TOKEN`); with no token the endpoint does not exist (404). Numbers come from the
   `ops_stats()` database function, the single cross-tenant read, which returns aggregates only.
   The worker also exports its own call counters and a latency histogram. Series: classified (rate
   gives per minute), auto and to-a-person counts, corrections, queue depth and age of the oldest
   waiting job, latency p50 and p95, model errors, last evaluation accuracy (`eval_runs`, written by
   `scripts.classify_eval`).
5. **Prometheus and Grafana in compose**, each capped with `mem_limit: 300m`, ports bound to
   127.0.0.1 (9090, 3001), seven days or 500 MB of history. The Grafana admin password comes from
   `.env` (`GRAFANA_ADMIN_PASSWORD`); compose refuses to start without it. The "MailDesk AI Ops"
   dashboard and the Prometheus data source are provisioned from files. `python -m
   scripts.observability_setup` creates the token and password once.
6. **AI Health page** (admin only, permission `ai:read`, enforced by the API): five headline
   numbers for the tenant over 24 hours and the 25 most recent calls.

## Memory
Measured with the stack running: Prometheus about 21 MB and Grafana about 100 MB resident (both far
under their 300 MB caps), so about 120 MB added; no other new process. See `runbooks/ai-ops.md` for
the suggested WSL memory cap.

## Consequences
- Counts that come from table totals (classified, corrections) can drop when mail is purged or
  re-classified; Prometheus treats that as a counter reset, which is fine for `rate()`.
- Prometheus reaches the host through `host.docker.internal`; the API and worker keep listening on
  127.0.0.1 only.
