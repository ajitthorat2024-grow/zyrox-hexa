# CLAUDE.md: MailDesk AI Email + AI ChatBot platform

Read this first in every session. It tells you what we are building, where the truth lives, and the rules you must never break.

## What this product is

MailDesk AI is a multi-tenant SaaS for customer support. One self-hosted AI core serves two channels:

- **Email**: read every incoming email, stop spam, read attachments, classify it, look up that customer's own records, then either auto-reply with real facts or send it to a person for approval.
- **Chat**: a website chat widget (or the client's own bot through our API) that answers live in seconds with the same knowledge, customer data and guardrails, and hands over to a human agent when needed.

People only see what needs them: the approval queue, spam, live handoffs, and the audit trail. Everything is encrypted from inbox to reply, and all data stays in India (AWS Mumbai, ap-south-1).

Start volume 5,000 emails/day, design target 1M/month.

## Source of truth (read before designing anything new)

| Topic | Document |
| --- | --- |
| Product features per screen | `docs/01-product-spec.md` |
| Look and feel, tokens, components | `docs/02-ui-spec.md`, `design/tokens.css`, `design/screens/*.dc.html` |
| Dashboard API | `docs/03-api-contract.md` |
| Tables | `docs/04-data-model.md` |
| Order of work | `docs/05-build-plan.md` |
| System design (frozen v1.0 + v1.1) | `reference/email-platform-hld.html` |
| How every backend layer works | `reference/Developer_Guide_v1.0.md` |
| Connector layer detail | `reference/email-connector-architecture/` |

The system design is **frozen**. If a change is needed (new table, new service, new data store, changed default), write a short ADR in `docs/adr/` first and ask the human before coding it.

## Stack

- **Backend**: Python 3.12, FastAPI, Pydantic v2, SQLAlchemy 2 + Alembic, PostgreSQL 16 + pgvector (data, job queue with SKIP LOCKED, outbox, vectors), Valkey (chat sessions), S3/MinIO (raw mail, files). `uv` for dependencies.
- **AI**: Qwen on vLLM (Ollama on laptops) behind one client in `src/zyrox/llm/`; bge-m3 embeddings + reranker; scikit-learn fast classifier. Langfuse + OpenTelemetry tracing.
- **Dashboard**: Next.js (App Router) + TypeScript strict, Tailwind CSS with our tokens, shadcn/ui (Radix) primitives restyled to our tokens, TanStack Query, typed client generated from the FastAPI OpenAPI schema (`openapi-typescript`). MSW mocks for building screens before the backend is ready.
- **Chat widget**: small Preact script, `apps/chat-widget/`.
- **Infra**: Docker Compose locally; Terraform + ECS on AWS Mumbai; GPUs on RunPod Secure Cloud; GitHub Actions.

## Repository layout

```
src/zyrox/      Python logic, one folder per layer (connectors, ingest, queue, preprocess, spam,
                   extract, classify, customer, rag, compose, guardrails, policy, cases, effects,
                   chat, llm, aiops, common)
apps/api/          FastAPI app (dashboard API, webhooks, chat WebSocket)
apps/worker/       pipeline jobs + outbox dispatcher
apps/extractor/    slow attachment worker
apps/dashboard/    Next.js console (the 10 screens)
apps/chat-widget/  website widget
migrations/  prompts/  policies/  ml/  evals/  tests/  infra/  runbooks/  docs/adr/
```

## Commands

```
make up            # start Postgres, MinIO, Valkey, Mailpit
make migrate       # alembic upgrade head
make api           # FastAPI on :8000
make worker        # pipeline + dispatcher
make dash          # Next.js on :3000
make lint          # ruff, mypy --strict, eslint, tsc
make test-fast     # unit tests
make test-db       # create and migrate the platform_test database
make test          # unit + integration (needs make up)
make e2e           # Playwright tests for the dashboard, on mock data
make openapi       # export OpenAPI and regenerate apps/dashboard/src/api/schema.ts
```

If a command does not exist yet, create it in the Makefile rather than running long ad-hoc commands.

## Rules you must never break

1. **Tenant isolation.** Every business row has `tenant_id`, Row-Level Security is on, and every DB session comes from `zyrox.common.db` which sets `app.tenant_id`. Never use a superuser connection in app code. Every new table gets an isolation test in `tests/isolation/`.
2. **Facts only from records.** A reply may only state numbers, dates, names and amounts that exist in the customer record or an approved knowledge document. The grounding check (G6b) blocks anything else and sends it to a person.
3. **Every outgoing action goes through the outbox** (`effect_outbox`) with an idempotency key, in the same transaction as the decision. Never call Gmail/SES/SMTP send directly from request code.
4. **Customer databases are read-only.** Use a read-only user or replica. Never write to a client's system.
5. **Personal data never reaches logs, traces or test fixtures.** Log IDs, not names or bodies. Mask PII before the LLM; fence email text as data in prompts.
6. **Encrypted everywhere.** TLS on every hop; S3 and RDS encrypted with KMS; secrets only in Secrets Manager/Vault (store the path, never the value).
7. **Kill switch and send caps** are checked by the dispatcher before every send.
8. **Every decision and human action writes an `audit_events` row** (append-only) and carries the `trace_id` and `manifest_id`.
9. **Prompts and policies are data**: versioned files in `prompts/` and `policies/`, changed by PR, tested by evals.
10. Money is `Decimal` with currency; time is UTC in storage, IST only on screen.

## UI rules

- Match the screen designs in `design/screens/` and the tokens in `design/tokens.css`. Do not invent new colours; add a token if one is truly missing.
- Every screen that shows an AI decision also shows **why** (reason + confidence) and links to its trace.
- Risky actions (auto-send on, threshold change, kill switch off, block sender) need a confirmation; threshold and auto-send changes need a second admin's approval.
- Accessible: real buttons/links/labels, visible focus, 4.5:1 text contrast, 44px touch targets, keyboard shortcuts on the approval queue (A approve, E edit, R reject, J/K next/previous).
- Works at 390px wide (menu stacks, tables scroll in their box).
- Plain, friendly English in the UI. Say "Needs approval", not "HITL queue".

## How to work

- Small PRs (under ~400 lines). Branch names `feat/…`, `fix/…`, `chore/…`. Commit messages `area: what changed`.
- Write tests with the code: unit for logic, integration for DB/queue, Playwright for each dashboard screen's main flow.
- **Check every gate's exit status directly before each commit.** The simplest way: `uv run python -m scripts.run_gates` (add `--full` before a PR); it runs each gate without a pipe and writes `.claude/reports/gates-latest.md`. By hand, run Semgrep as
  `uvx semgrep@1.187.0 scan --config p/default --error --metrics=off --exclude reference --exclude design`
  and look at its exit code (`&&`, `set -e`, or `echo $?`). Never pipe it into `grep`, `tail` or `head`:
  a pipe replaces the exit code with the last command's, so a failing scan looks like a pass. Do the same for
  `ruff`, `mypy` and `pytest`. Do not commit while any of them fails, and fix a finding rather than silence it.
- Before saying a task is done: `make lint test-fast` passes and you have run the feature once.
- Follow the milestone order in `docs/05-build-plan.md`. Do not start a later milestone's backend before the earlier one's tests pass.
- When something is unclear in the spec, check the reference docs, then ask. Do not guess business rules (refund limits, thresholds).

## Agent team (how to build with subagents)

Work is done by a small team of Claude Code subagents in `.claude/agents/`, driven by the main session (the "lead"). The tasks are in `plan.md`; one task is one branch and one PR.

| Agent | Job | Can change files? |
| --- | --- | --- |
| `planner` | Turns a task into steps, interfaces and acceptance tests; says if an ADR is needed | Only plans in `.claude/reports/` and status in `plan.md` |
| `qa` | Writes tests from the spec (not from the code) | Tests only |
| `coder` | Makes the tests pass; fixes what the tester reports | Yes |
| `tester` | Runs every gate (`scripts/run_gates.py`), checks exit codes, writes the report | No |
| `reviewer` | Security, privacy (no mail text), tenant isolation, frozen design | No |
| `devops` | Commits, pushes the feature branch, opens the PR | Git only, never merges |

Flow: planner → (ADR? ask Ajit) → qa → coder → tester → fix loop (coder ↔ tester, **at most 3 tries, then stop and ask Ajit**) → reviewer → devops → PR. Ajit reviews and merges.

Start a task with `/run-task M4.5` (or "run task M4.5", or `/run-task next`). Other skills in `.claude/skills/`: `run-all-gates`, `add-migration`, `open-pr`, `plan-milestone`, `write-adr`.

Guard rails in `.claude/settings.json` and `.claude/hooks/`: no push to `main`, no force push, no merge, no `--no-verify`, no reading `.env` or `.secrets/`, no gate piped into `grep`/`tail`/`head`, no mail files outside `tests/fixtures/emails/`. Changes to the settings, hooks or CI need Ajit's approval. If a guard blocks you, that is a rule, not a bug: stop and ask.

## Real mail rule (ADR-0012)

While a real mailbox is connected: never write real mail (subjects, bodies, addresses, names) into the repo, fixtures, commits, PR text, logs or chat. Fixtures use reserved example domains only. Mailboxes are `draft_only`; nothing sends except through `zyrox.effects.dispatch`. The Gmail scope stays `gmail.readonly` (the one-off seed script in `scripts/` uses `gmail.insert` for the demo mailbox only, ADR-0019).
