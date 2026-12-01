# 05 Build plan with Claude Code

Ten milestones. Each one is a set of small PRs that ends with something you can click. The order puts the screens on mock data early (so you can show clients) while the real pipeline is built underneath.

How to use: open Claude Code in the repo, paste the milestone's starter prompt, let it plan, approve the plan, and let it work PR by PR. At the end, check the "Done when" list yourself.

| # | Milestone | Screens that become real | Rough size |
| --- | --- | --- | --- |
| M0 | Repo bootstrap | — | 2–3 days |
| M1 | Database, tenancy, auth | S1 | 1 week |
| M2 | Dashboard shell + all 10 screens on mock data | all (mock) | 1.5 weeks |
| M3 | Email in: connectors, ingest, queue, preprocess, spam | S3 list, S5 | 2 weeks |
| M4 | Understand: classifier, customer lookup, knowledge search | S3 detail, S8 | 2–3 weeks |
| M5 | Decide and act: compose, guardrails, policy, outbox, approvals | S4, S10 rules + kill switch | 2 weeks |
| M6 | Chat: gateway, widget, own-bot API, takeover | S6 | 2 weeks |
| M7 | Audit, traces, AI Ops, overview stats | S7, S2 | 1 week |
| M8 | Connectors hub complete + team settings | S9, S10 team | 1.5 weeks |
| M9 | Hardening and AWS deploy | — | 2 weeks |

Sizes assume one developer working with Claude Code; treat them as a guide, not a promise.

---

## M0 Repo bootstrap

**Starter prompt**
> Read CLAUDE.md and docs/. Create the monorepo skeleton from the layout in CLAUDE.md: pyproject.toml with uv, ruff, mypy strict, pytest; src/platform with empty layer packages and common/config.py (pydantic-settings); apps/api FastAPI app with /healthz; apps/worker entry point; apps/dashboard Next.js App Router with TypeScript strict, Tailwind, ESLint, Prettier; docker-compose.yml with Postgres 16 + pgvector, MinIO, Valkey, Mailpit; Makefile with the commands in CLAUDE.md; .env.example; pre-commit with ruff, mypy, gitleaks; GitHub Actions pipeline 1 (lint, type check, tests). Keep each step a separate commit.

**Done when**: `make up && make api && make dash` runs; CI is green on an empty PR.

## M1 Database, tenancy, auth

**Starter prompt**
> Implement migrations for tenants, users, user_sessions, audit_events, tenant_settings (see docs/04-data-model.md and the Developer Guide chapter 10). Turn on RLS with the tenant_isolation policy and build platform.common.db that sets app.tenant_id per transaction. Add tests/isolation that prove tenant A cannot read tenant B. Then build auth from docs/03-api-contract.md: email+password (argon2), Google OIDC, TOTP MFA, session cookies with CSRF, lockout after 5 failures, /me. Build the S1 Sign in screen to match design/screens/Login.dc.html. Write an ADR for the new tables first.

**Done when**: you can sign in as the seeded admin with MFA; isolation tests pass; every sign-in shows in audit_events.

## M2 Dashboard shell + all screens on mocks

**Starter prompt**
> Build the dashboard design system from docs/02-ui-spec.md and design/tokens.css: Tailwind theme from tokens, the components in section 6, the side menu + header shell, routes in section 10. Generate a typed API client from docs/03-api-contract.md (write an OpenAPI stub in apps/api first) and use MSW with seed data copied from design/screens/*.dc.html. Build all 10 screens to match the designs, including empty, loading and error states, URL-driven selection, keyboard shortcuts on approvals, and 390 px layout. Add a Playwright test per screen.

**Done when**: all 10 screens work on mock data and look like the design canvas side by side; Playwright passes; axe has no serious issues.

## M3 Email in

**Starter prompt**
> Follow the Developer Guide sections 9.1 to 9.6 and the connector design in reference/email-connector-architecture. Build the connector interface, Gmail (OAuth, Pub/Sub push, history sync, watch renewal) and IMAP/SMTP connectors, ingestion with de-duplication and raw mail to S3, the Postgres SKIP LOCKED job queue, preprocessing, and the spam/auto-mail filter writing spam_verdicts. Expose GET /messages and the /spam endpoints, and switch S3 (list) and S5 from mocks to the real API. Release must re-queue the message; block-sender writes sender_blocklist.

**Done when**: an email sent to the test Gmail shows in Inbox within 60 s; a spam test mail lands in Spam; release puts it back into Inbox; replays don't create duplicates.

## M4 Understand

**Starter prompt**
> Build layers 3b, 4, 5 and 5b from the Developer Guide: attachment extraction (ClamAV, Docling, OCR), the classifier (rules, then fast ML, then LLM via platform.llm with JSON schema output and guardrails G3/G4), the identity resolver and read-only customer context connector using customer_sources, and RAG over kb_documents with pgvector. Build the S8 Knowledge screen against the real API, including upload, indexing job, approve, retire and test-query. Fill the S3 detail panel (classification, entities, customer match) from the real API. Add the topic correction flow.

**Done when**: a refund email shows topic, order ID, matched customer and refund record; a test question in Knowledge cites the right section; a retired document is never used.

## M5 Decide and act

**Starter prompt**
> Build layers 5c, 6, 7 and 8: template composer with grounding check G6b, policy engine reading versioned policies, review_items and draft_replies, the effect_outbox dispatcher with idempotency keys, rate limits, send caps and the kill switch. Implement the /review-items and /settings/kill-switch and /policies endpoints and connect S4 Needs approval and the S10 rules and kill switch to them. Approve must re-run grounding on edited text and return grounding_failed with the unmatched facts. Policy changes that turn on auto-send need a second admin.

**Done when**: a simple refund question is auto-replied with correct facts; a ₹42,990 refund waits in Needs approval; approving sends exactly once even if clicked twice; kill switch stops all sends within 5 s.

## M6 Chat

**Starter prompt**
> Build layer 11 from the Developer Guide 9.14: WebSocket gateway, Valkey session memory, bounded agent loop (max 4 tool calls) using the same classifier, customer context, RAG and guardrails, streamed answers on the vLLM priority lane, handoff and takeover. Build apps/chat-widget (Preact, email-code sign-in) and the /public/chat/messages API for clients' own bots. Connect S6 Chats over /ws/agent.

**Done when**: widget first words under 1.5 s on the dev GPU; "talk to a person" moves the chat to Asking for a person and notifies agents; takeover stops the AI; two agents cannot take the same chat.

## M7 Audit, traces, AI Ops, overview

**Starter prompt**
> Make every pipeline step emit OpenTelemetry spans into Langfuse with one trace_id per message and write audit_events for every decision and human action. Build /audit-events, /traces/{id}, CSV export, /stats/* with the stats_hourly rollup job, and /aiops/health (cost meter, drift status, model version from release_manifests). Connect S7 and S2 to the real API.

**Done when**: any message in Inbox or Chats opens its trace in one click with all steps; Overview numbers equal the audit log for the same range.

## M8 Connectors hub + team

**Starter prompt**
> Finish S9: SES connector, chat widget embed setup, own-bot API keys, customer sources for postgres, mysql, sqlserver, rest and csv with the read-only proof and field mapping UI, Slack and email alerts, connector health status pushed on /ws/agent. Finish S10 team management (invite, roles, remove) and data settings.

**Done when**: each connector type can be added, tested, shown as connected and removed from the UI; a writable database user is rejected.

## M9 Hardening and deploy

**Starter prompt**
> Follow Developer Guide chapter 17 and the AWS v1.1 addendum in reference/email-platform-hld.html. Write Terraform for dev/staging/prod in ap-south-1, pipelines 2 to 7 and 16 in GitHub Actions with OIDC, load tests (email burst + 200 chats), security scans, backup/restore drill, and runbooks for every alert. Fix what the tests find.

**Done when**: staging runs end to end on AWS; load test meets the targets in docs/01-product-spec.md section 4; restore drill succeeds.

---

## Tips for working with Claude Code on this repo

- Start each session with: "Read CLAUDE.md, then docs/05-build-plan.md milestone Mx. Make a plan before coding."
- Ask for one PR at a time and review the diff before the next.
- When the AI suggests changing the design (new table, new service), ask it to write the ADR first.
- Keep `design/screens/` open next to the running dashboard to compare.
