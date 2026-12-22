# Remaining work plan (20 Dec 2026, from develop at 798a6a4)

All decisions are in ADR-0028 to ADR-0032 and `docs/decisions-log.md` (rows dated 2026-12-20, "taken by default; revisit"). Each PR is under about 400 lines, one branch each, branched from the latest `develop`. Migration numbers are the next free one when coding (0025 onward); the coder checks. Every PR with a new table needs an isolation test in `tests/isolation/`. Every PR that touches routes runs `make openapi`. Mail text never goes in logs, fixtures or PR text.

## Still returning 501 (from `apps/api/stubs.py`)
- Chats: `GET /conversations`, `/conversations/stats`, `/conversations/{id}`; `POST /conversations/{id}/takeover|messages|release|resolve`.
- Audit: `GET /audit-events`, `/audit-events/export.csv`, `/traces/{trace_id}`.
- Knowledge: `GET` and `POST /kb/documents`, `POST /kb/documents/link`, `/kb/documents/{id}/approve|retire`, `POST /kb/test-query`.
- Overview/health: `GET /aiops/health`.
- Inbox: `GET /attachments/{id}/url`, `POST /messages/{id}/escalate`.
- Needs approval: `GET /review-items/{id}`; `POST /review-items/{id}/approve|reject|assign`.
- Connectors: `GET`, `POST /channel-accounts`; `POST /channel-accounts/{id}/test`; `DELETE /channel-accounts/{id}`; `POST /channel-accounts/{id}/api-key`; `POST /customer-sources`, `POST /customer-sources/test`, `DELETE /customer-sources/{id}`.
- Settings: `GET`/`PUT /settings/kill-switch`; `GET /policies/current`; `POST /policies/proposals`, `/policies/proposals/{id}/approve`; `POST /users/invite`; `PATCH`, `DELETE /users/{id}`; `GET`/`PUT /settings/data`.

## Tier 1: real-mode screens (do first, in this order)
| # | Branch | What | Size | Needs | Migration | Test headlines |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | `docs/adrs-remaining-screens` | ADR-0028 to 0032, decisions log, this plan | docs only | none | no | lead's gates; merge before the rest |
| 2 | `feat/real-settings-killswitch-data` | `GET/PUT /settings/kill-switch`, `GET/PUT /settings/data` (columns exist in `tenant_settings`); read-only region and kms alias from config | ~250 | 1 | no | non-admin gets 403; flip is audited with old/new; retention outside 7..90 is 422; tenant isolation; change takes effect on next read |
| 3 | `feat/real-users-admin` | `POST /users/invite`, `PATCH`, `DELETE /users/{id}`. Default: invite returns a one-time link to the admin; no email is sent (outbox is M5.3) | ~300 | 1 | maybe (invite token column; planner checks) | cannot demote or remove the last admin; cannot act on another tenant; token single-use and expires; no email text in logs |
| 4 | `feat/real-escalate-aiops` | `POST /messages/{id}/escalate` (creates a `person` review item, reuses `review_items`) and `GET /aiops/health` mapped from `/ai-ops` | ~250 | 1 | no | escalate twice makes one item; reason stored masked; health shows only "not measured" where no source |
| 5 | `feat/real-review-detail` | `GET /review-items/{id}` read-only (facts, draft with live-filled slots, checks) | ~250 | 1 | no | tenant isolation; customer values are not stored; customer system down shows "unavailable" |
| 6 | `feat/real-audit-list-export` | `GET /audit-events` (filters, cursor) and `export.csv` per the decisions log | ~380 | 1 | no | export holds IDs only (no subject, address, name); formula cells escaped; 31-day and 100k caps; supervisor allowed, agent 403; export writes `audit.exported`; tenant isolation |
| 7 | `feat/real-traces` | `GET /traces/{trace_id}` built from `audit_events`, `llm_calls` and jobs for one trace id; no new table | ~300 | 6 | no | steps ordered with offsets; unknown id 404; another tenant's id 404; no mail text in any step detail |
| 8 | `feat/real-policies-read` | `GET /policies/current` (active row plus pending) | ~120 | 1 | no | returns active version; no row seeds v1; any signed-in role |
| 9 | `feat/real-policy-proposals` | ADR-0028: `policy_proposals`, propose, approve; Settings wiring | ~380 | 8 | yes | same admin cannot approve (403); risky detection (lower confidence, raise amount, sensitive off person); stale proposal 409; `auto_send` 422; isolation |
| 10 | `feat/real-customer-sources-write` | ADR-0030: create, test-before-save, delete | ~330 | 1 | no | password never in response, log or audit; writable role rejected; second active 409; delete removes secret; private host refused |
| 11 | `feat/real-channel-accounts` | list, test, delete, create `imap_smtp` from existing connector; other types 422 "not available yet" | ~350 | 1 | no | secret path only; delete keeps mail; `draft_only` default; isolation |
| 12 | `feat/real-channel-api-key` | `POST /channel-accounts/{id}/api-key` (key shown once, hashed at rest; reuse the REST ingest key table of migration 0006) | ~200 | 11 | no | key returned once; old key stops working; hash only stored |
| 13 | `feat/real-chats-read` | ADR-0031: `conversations`, `chat_messages`, list, detail, stats (empty state in real mode) | ~380 | 1 | yes | isolation on both tables; status filter; stats counts; names not stored; retention purge covers chats |
| 14 | `feat/real-chats-actions` | takeover (409 `already_handled`), reply, release, resolve, optimistic version | ~350 | 13 | no | two sessions race, one wins; reply only by assignee; each action audited; no text in logs |
| 15 | `chore/found-15-dec-cleanups` | reviewer nice-to-haves, example-domain test fixes, test-connection wording | ~250 | none | no | `scoreText` 899/1000 = 89.9%; no real-looking email in `tests/` |

PRs 2 to 15 are mostly independent; 2 to 8 can run in any order, 9 needs 8, 12 needs 11, 7 needs 6, 14 needs 13.

## Tier 2: milestone items (was set aside; Ajit's latest message says complete everything, so after Tier 1)
| # | Branch | What | Size | Needs | Migration | Test headlines |
| --- | --- | --- | --- | --- | --- | --- |
| 16 | `feat/m4-6a-1-kb-tables-index` | ADR-0029: tables, upload, `kb_index` job | ~400 | 1 | yes | isolation; txt/md/html chunked at headings; reindex idempotent; unsupported type failed |
| 17 | `feat/m4-6a-2-kb-search-approve` | search function, approve (retires old), retire (chunks deleted), test query, link fetch with SSRF checks | ~400 | 16 | no | retired document never returned; tenant A never sees B's chunks; approve twice leaves one approved; SSRF cases refused |
| 18 | `feat/m4-6b-knowledge-screen` | S8 on the real API, Playwright main flow | ~350 | 17 | no | upload to approved to test query with cited section |
| 19 | `feat/m4-7a-attachment-safety` | ClamAV container, size/type limits, quarantine, `attachments` scan state, `GET /attachments/{id}/url` | ~400 (ADR needed first: ClamAV service and result table; planner drafts it) | none | yes | EICAR infected and never reaches the model; type from content |
| 20 | `feat/m4-7b-attachment-text` | Docling text, key fields by regex, PII masked first (ADR needed for the dependency) | ~380 | 19 | maybe | invoice PDF fixture gives invoice number and amount |
| 21 | `chore/m4-close-out` | M4.8 end-to-end checks on fixtures | ~200 | 18, 20 | no | refund mail shows topic, order, customer, refund; KB cites section; retired doc unused |
| 22 | `feat/m5-3a-outbox` | ADR-0032: `effect_outbox`, enqueue with idempotency key | ~350 | 21 | yes | approving twice makes one row; payload has ids only; isolation |
| 23 | `feat/m5-3b-dispatcher` | dispatcher, caps, kill switch check, back-off, dead rows to review; sends go to Mailpit | ~400 | 22, 2 | no | kill switch stops sends within 5 s; caps; `draft_only` still blocks; crash mid-send resends once |
| 24 | `feat/m5-4a-review-actions` | approve (re-run grounding, `grounding_failed` list), reject, assign, optimistic version | ~380 | 23, 5 | no | edited text with invented amount blocked; double approve sends once; second agent gets 409 |
| 25 | `feat/m5-4b-review-screen` | Needs approval on the real API, shortcuts A E R J K, Playwright | ~350 | 24 | no | the 42,990 refund waits and approving sends once (Mailpit) |
| 26 | `feat/m5-5-rules-kill-switch-screen` | Settings rules table, kill switch, second-admin flow wired end to end; allow `auto_send` proposals | ~300 | 9, 23 | no | one admin cannot turn on auto-send; kill switch works from the screen |
| 27 | `chore/m5-close-out` | M5.6 four end-to-end checks on fixtures and Mailpit | ~250 | 25, 26 | no | simple refund auto-replied to Mailpit with correct facts; big refund waits; double approve once; kill switch under 5 s |
| 28 | `fix/hardening-after-m5-2d` | the hardening list: `record_system_event` with `trace_id` and `manifest_id`, deferral caps (customer-system and `fetch_context`), cache returns copies, 120-char `known_names` cap, 44px brand link, CPU-time timing tests, grounding gap for glued prefixes such as `ZR-2026-12-14` | ~380; split 28a/28b if over | none (best before 22) | no | each item has a test |

Dependencies note: 28 should land before 22 so the outbox uses `record_system_event` with `manifest_id`. Items 19 to 20 each need their ADR (ClamAV, Docling) written first; the planner drafts them and, under the pre-approval, the lead records the recommended option.

## Tier 3: optional, do last (Ajit's earlier "keep aside")
- CSV customer connector (copies client data into our storage; deferred 2026-12-14). Needs its own ADR; ~350 lines.
- Chat widget and gateway (M6): WebSocket gateway, Valkey sessions, bounded agent loop (4 tool calls), `apps/chat-widget` Preact, `/public/chat/messages`. About four PRs of ~400 lines: `feat/m6-gateway-sessions`, `feat/m6-agent-loop`, `feat/m6-widget`, `feat/m6-public-api`. Needs 14 and 23.
- Other customer connectors (mysql, sqlserver, rest), SES connector, Slack/email alerts (M8).
- M7 rollup job and Langfuse spans, M9 Terraform/deploy/load tests: not requested now; listed so they are not forgotten.

## Required for the demo / real mode
Tier 1 items 2 to 14 give every screen a real backend (Chats show an empty state, Knowledge and approvals' actions still need Tier 2). To demo Knowledge and sending to Mailpit, add Tier 2 items 16 to 18 and 22 to 27. Items 19 to 21 (attachments) and 28 are not needed for the demo but are in the milestone list.

## Open items for Ajit on review (defaults already logged)
- Privacy-adjacent defaults: retention range 7 to 90, audit export fields, no stored chat names, KB personal-data warning. Confirm or overrule in the final PR.
- Users invite sends no email in V1 (link shown to the admin). Needs his yes before any email invite.
- NOTE (from PR 5 review): PR 24 must refuse approve server-side for unavailable and person-mode review items (decisions-log 2026-12-21).
- PR 15 additions (from PR 6 review): share the channel/result CTE between _SELECT and _COUNT in src/zyrox/audit_log/service.py; escape_cell also for formulas after leading whitespace; note count/stream different transactions in decisions-log; fix flaky ai-health-tabs.spec.ts 'chips carry words' (wait for data before innerText).
- PR 15 additions (from PR 7 review): length/format cap (e.g. [A-Za-z0-9._:-]{1,64}) on customer_ref/topic/gate/model_version/policy_version/manifest_id passed through in src/zyrox/audit_log/trace.py.
- LESSON: pre-commit ruff hook wants apps.* and zyrox.* imports in ONE block (no blank line) in tests; check imports by running the real hook or ruff via pre-commit.
