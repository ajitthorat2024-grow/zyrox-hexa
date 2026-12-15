# plan.md: task list for the agent team

This is the work queue for Claude Code's agent team (see "Agent team" in `CLAUDE.md`). Each task
below is **one branch and one pull request**, under ~400 changed lines. Run one with:

```
/run-task M4.4        or        run task M4.4        or        /run-task next
```

The lead agent plans it, has QA write tests from the spec, has the coder build it, runs every gate,
lets the coder fix failures (at most 3 tries, then it stops and asks you), has the reviewer check
it, and opens a PR. **Only Ajit merges into `main`.**

Sources: `docs/05-build-plan.md` (M4, M5), `docs/08-m4-plan.md`, Developer Guide 9.6 to 9.12,
`docs/03-api-contract.md`, `docs/04-data-model.md`, ADRs 0011 to 0017.

**Status values:** `todo`, `planned`, `in progress`, `in review (PR #n)`, `done`, `blocked: <why>`.
The lead updates the status; you change it to `done` after you merge.

Already done in M4 (do not redo): LLM client (ADR-0011), classifier tiers 1 and 3 (ADR-0013),
corrections and example bank (ADR-0014), classifier eval (ADR-0015), company and personal mailboxes
(ADR-0016), fast routing with one run at temperature 0 (PR #38), AI observability (ADR-0017).

---

**Order of work (changed 2026-12-13, see `docs/decisions-log.md`):** M4.5, RED-AUDIT, M5.1 and M5.2
(limited to refund and delivery status drafts, nothing sent), then M4.6a, M4.6b, M4.7a, M4.7b, M4.8,
then M5.3, M5.4, M5.5, M5.6. The sections below follow this order.

---

## M4 Understand (remaining)

### M4.4 Fast ML tier for the classifier
- **Status:** done (M4.4a, M4.4b PR #47, M4.4c PR #49 merged)
- **Branch:** `feat/m4-4-fast-ml-tier`
- **Follow-up chore M4.4b-followups:** done (PR #48 merged into develop)
- **Needs:** nothing
- **Spec:** Developer Guide 9.7 (tier 2), `docs/08-m4-plan.md` PR 4, ADR-0013, ADR-0015.
- **Build:** one embedding per cleaned email (bge-m3), a per-tenant scikit-learn logistic regression
  trained from the tenant's own example bank, a per-tenant confidence threshold. When tier 2 is sure,
  the LLM is skipped. Too few labelled examples means tier 2 stays off for that tenant (cold start).
- **Done when:** a confident mail is classified without an LLM call (visible in `llm_calls`);
  with no training data everything still works through rules and the LLM.
- **ADR:** needed. New dependencies (scikit-learn, an embedding model) and the `email_embeddings`
  table. Ask Ajit: compute embeddings through Ollama's `bge-m3` (no PyTorch on the laptop) or
  through a Python library?

### SYN1 Synthetic Company dataset (Demo Retail)
- **Status:** done (SYN1a #50, SYN1b #51, SYN1d #52, SYN1c #53; Demo Retail mail is in use by the eval runs and M4.5)
- **Note:** SYN1 is done: the 800 mails were imported into the demo Gmail on 12 Dec.
- **Branch:** `feat/synthetic-company-dataset` (PR base `develop`; split SYN1a, SYN1b, SYN1d, SYN1c)
- **Needs:** M4.4 done
- **Spec:** ADR-0019 (to write), ADR-0012, ADR-0014, ADR-0016, `.claude/reports/auto-plan.md`.
- **Build:** a seeded generator (no LLM) for 800 invented Indian retail support emails (Hinglish,
  typos, PDFs, 10 % spam), a labels file, and a fake read-only customer database (`demo_customers`)
  that M4.5 will read; import into the demo Gmail with `users.messages.import` (script-only
  `gmail.insert` scope, never sends); labels into `corrections` with `source`; `classify_eval`
  reports human and synthetic accuracy separately.
- **Done when:** Demo Retail shows 800 mails after Ajit connects the mailbox ("connected" hand-off),
  and `classify_eval` prints separate human and synthetic lines.
- **ADR:** needed (ADR-0019), already accepted by Ajit in `docs/decisions-log.md`.

### ISO Tests isolated from the dev database, bucket and worker
- **Status:** done (PR #61)
- **Plan:** `.claude/reports/iso-plan.md`

### EVAL-HIST Keep every classify_eval run and show it on AI Health
- **Status:** done (PRs #66, #67)
- **Plan:** `.claude/reports/eval-hist-plan.md`
- **Branch:** `feat/eval-run-history` (a: migration, ADR-0022, save and backfill), `feat/eval-history-page` (b: API and dashboard); base `develop`
- **Needs:** nothing
- **Build:** extend `eval_runs` (counts only), `GET /api/v1/ai-health/evals`, 3 score cards, trend chart, top-mistakes table, backfill of the two Demo Retail runs from 2026-12-13.
- **ADR:** ADR-0022 (extends an existing table), accepted by Ajit's request.

### M4.5 Identity resolver and read-only customer context
- **Status:** done (PRs #68, #69, #70)
- **Plan:** `.claude/reports/m4-5-plan.md` (three PRs, all merged: a table and connector, b resolver and job, c API and Inbox)
- **Branch:** `feat/m4-5-customer-lookup`
- **Needs:** nothing
- **Spec:** Developer Guide 9.8 steps 1 to 4, `docs/04-data-model.md` `customer_sources`,
  `docs/03-api-contract.md` `GET /messages/{id}` (`customer` field) and Connectors
  `/customer-sources`. CLAUDE.md rules 2 and 4.
- **Build:** the `customer_sources` table; a read-only connector (start with Postgres and CSV) with a
  "read-only proof" check; the identity resolver (sender email first, then order id or phone from
  the entities; no match means no guess); the ownership check G6a; a 5-minute cache. The Inbox
  detail panel shows the matched customer and their record.
- **Done when:** a refund mail from a known customer shows the matched customer and refund record
  in Inbox; a mail from an unknown sender shows "no match"; a writable database user is rejected.
- **ADR:** needed. Decide `customer_links` table vs columns on `classifications` (data model note),
  how connection secrets are stored (path only, never the value), and the demo customer database
  (a seeded local Postgres schema with invented customers).

### M4.5d Test connection button for an existing customer source
- **Status:** planned
- **Plan:** `.claude/reports/m4-5d-plan.md`
- **Branch:** `feat/m4-5d-test-connection-button`
- **Needs:** M4.5 (done)
- **Build:** dashboard only: a Test connection button in the Connectors Manage dialog for a saved customer source, showing each check as Passed or Failed; MSW mock, Playwright and axe.
- **ADR:** not needed.

### RED-AUDIT PII redaction audit and fixes
- **Status:** planned (plan: .claude/reports/red-audit-plan.md, gaps: .claude/reports/red-audit-gaps.md; ADR-0024 and Q1 to Q6 need Ajit)
- **Branch:** `feat/red-audit-pii`
- **Needs:** nothing
- **Spec:** CLAUDE.md rule 5, ADR-0012, `docs/decisions-log.md` (M4.5 privacy entries).
- **Build:** first an audit report (no code): list where PII (names, phones, emails, PAN, Aadhaar,
  card and UPI ids, addresses) is redacted today and where it can leak (LLM prompts, logs,
  `eval_runs`, the customer panel, demo screens), and which tests cover each place. Report the gaps
  to Ajit first, then fix them: a redaction module, about 50 Indian-format PII samples (including
  Hinglish), tests that LLM prompts, logs and stored eval data hold no raw PII, and a "PII
  redacted" count on the AI Health page.
- **Done when:** the audit is reported; the samples are masked in prompts, logs and stored eval
  data in tests; AI Health shows the count.
- **ADR:** likely needed for how the count is stored; the planner decides.

### M5.1 Policy engine (G7), limited scope first
- **Status:** planned (see `.claude/reports/m5-limited-plan.md`; split M5.1, M5.2a to M5.2e; ADR-0025 and ADR-0026 accepted 2026-12-14; branch for M5.1 is `feat/m5-1-policy`)
- **Branch:** `feat/m5-1-policy-engine`
- **Needs:** M4.5 and RED-AUDIT (limited scope below; the full scope still follows M4.8)
- **Limited scope (POC demo):** refund and delivery status only; drafts only (`draft` or `person`), nothing is sent. The knowledge base and attachments are not needed for these replies. Other topics and `auto_send` follow M4.8.
- **Spec:** Developer Guide 9.10, `policies/`, `docs/03-api-contract.md` `/policies/*`.
- **Build:** versioned policy rows per tenant read from YAML; per topic mode
  (`auto_send | draft | person`), `min_confidence`, `max_amount`; sensitive categories always go to
  a person; the engine returns a decision with its reason.
- **Done when:** a ₹42,990 refund question is decided "person" by a `max_amount` rule; every
  decision writes `audit_events` with the policy version.
- **ADR:** needed (policy tables and versioning).

### M5.2 Composer and grounding check (G6b), limited scope first
- **Status:** M5.2b planned (see `.claude/reports/m5-2b-plan.md`; PR split M5.2b-1 tables+templates, M5.2b-2 context+decision tables); M5.2a done; M5.2c planned (see `.claude/reports/m5-2c-plan.md`); M5.2d planned (see `.claude/reports/m5-2d-plan.md`; branch `feat/m5-2d-draft-api-inbox`); M5.2e planned (see `.claude/reports/m5-limited-plan.md`; ADR-0025 and ADR-0026 accepted 2026-12-14)
- **Branch:** `feat/m5-2-composer-grounding`
- **Needs:** M5.1 and RED-AUDIT (limited scope; the full scope still follows M4.8)
- **Limited scope (POC demo):** drafts for refund status and delivery status only, from the customer record (M4.5); draft only, nothing is sent. Knowledge-base answers and attachment facts follow M4.8.
- **Spec:** Developer Guide 9.8 steps 5 to 6, CLAUDE.md rule 2, `docs/04-data-model.md`
  `review_items`, `draft_replies`.
- **Build:** the answer decision table per intent (start with refund status), approved templates in
  `prompts/`, the grounding check that every number, date, name and amount in the reply exists in
  the record or an approved document; `review_items` and `draft_replies` tables.
- **Done when:** a reply with an invented amount is blocked with the unmatched facts listed.
- **ADR:** needed (new tables, template format).

### Hardening after M5.2d
- **Status:** planned (small items found in review; one small PR)
- **Build:** `trace_id` and `manifest_id` on system audit events (one shared `record_system_event`);
  a deferral cap for permanent customer-system faults; the cache returns copies, not shared objects;
  a 120-character cap on each `known_names` entry; the brand link gets a 44px minimum height;
  timing tests use CPU time, not wall time; a cap on the deferral loop for non-connection errors in
  compose `fetch_context`, so a code bug does not retry every 5 minutes forever; the grounding gap
  where an invented prefix glued to an allowed date (for example `ZR-2026-12-14`) is not caught.
- **Done when:** each item has a test and `make lint test-fast` passes.

### Found 15 Dec
- **Status:** planned (order-id fix + `--fresh-demo` source check; plan in `.claude/reports/order-id-extraction-plan.md`)
- **BUG (priority after the demo):** order id extraction in `src/zyrox/classify/entities.py` `_ORDER` stops at the first dash after the digits, so `ZR-2026-000123` is read as `ZR-2026` and no real mail links to a customer record (772 links stored as method `none`, `owner_verified` false). Fix the regex for multi-part ids `PREFIX-YEAR-SEQ`, add tests, re-extract entities for existing classifications (regex only, no LLM), delete the `none` links, rerun `scripts/enqueue_customer_links.py` then `scripts/enqueue_compose.py`. Also check the sender emails of the synthetic mail against the demo customers (owner verification needs a matching sender).
- Restore the Customer data section to third place on the Connectors page (design order).
- `--fresh-demo` should keep the demo customer source active by running the same read-only checks as `POST /customer-sources/{id}/test` (about 35 lines plus a test); the seed now resets the source to pending.
- Test connection wording nice-to-haves.
- Reviewer nice-to-haves from the AI Health PRs: `scoreText` unit test (899/1000 -> 89.9%); hard-coded 'OK' word in sample step rows; retries wording on the Failed tile; sample data in the production bundle (use dynamic import); fixed 400 ms wait in `mock-seed-contract.spec.ts`; shared `SMALL_SAMPLE` constant.
- Pre-existing 'check by hand' email lines in `tests/unit/test_maildesk_name.py:44` and `test_run_gates.py:172-197`: switch to reserved example domains.
- Decide whether to raise or optimise the 500 KB large-file hook for design images (needs Ajit's approval).

### Rename to MailDesk AI
- **Status:** done (PR 1 code and screens #78; PR 2 docs, design and config text, 2026-12-14)
- **Build:** the product display name is "MailDesk AI" everywhere people read it; code, package, folder, env var, bucket, docker and repo names stay `zyrox` (ADR-0027); no logo.

### M4.6a Knowledge base: tables, indexing job, search
- **Status:** todo
- **Branch:** `feat/m4-6a-knowledge-backend`
- **Needs:** M4.4 (shares the embedding code)
- **Spec:** Developer Guide 9.9, `docs/03-api-contract.md` Knowledge (S8), guardrail G5.
- **Build:** `kb_documents` and `kb_chunks` (pgvector, HNSW), upload to S3, the indexing job
  (text, ~500-token chunks by heading, embeddings), the tenant-forced search function, approve
  (retires the previous version) and retire, `POST /kb/test-query` with sources.
- **Done when:** a test question cites the right section; a retired document is never returned;
  tenant A never sees tenant B's chunks.
- **ADR:** needed (new tables, pgvector index, reranker choice).

### M4.6b Knowledge screen on the real API
- **Status:** todo
- **Branch:** `feat/m4-6b-knowledge-screen`
- **Needs:** M4.6a
- **Spec:** `design/screens/Knowledge.dc.html`, `docs/02-ui-spec.md`, `docs/01-product-spec.md` S8.
- **Build:** switch S8 from mocks to the real API: list, upload, link, indexing status, approve,
  retire, test query with cited sources. Playwright test for the main flow.
- **Done when:** the whole S8 flow works against the real API and matches the design.
- **ADR:** not needed.

### M4.7a Attachments: safety first
- **Status:** todo
- **Branch:** `feat/m4-7a-attachment-safety`
- **Needs:** nothing
- **Spec:** Developer Guide 9.6 steps 1 and 6 (V1), `GET /messages/{id}` `attachments[].scan`.
- **Build:** the `extract_attachment` job on its own pool; size and count limits; real file type
  from the content, not the name; ClamAV scan (container in `docker-compose.yml`); infected files
  quarantined and never opened; Inbox shows clean / infected / pending.
- **Done when:** the EICAR test file is marked infected and never reaches the model.
- **ADR:** needed (ClamAV service in the stack, new table for attachment results).

### M4.7b Attachments: text from PDFs and Office files
- **Status:** todo
- **Branch:** `feat/m4-7b-attachment-text`
- **Needs:** M4.7a
- **Spec:** Developer Guide 9.6 steps 2 to 5 (V2).
- **Build:** Docling for digital PDFs and Office files; key fields by regex first; PII masked before
  any text goes to the model; the classifier gets a short summary, not the whole file.
- **Done when:** an invoice PDF fixture gives its invoice number and amount as entities.
- **ADR:** needed (Docling dependency). OCR for scans (V3) is left for later unless Ajit asks.

### M4.8 M4 close-out check
- **Status:** todo
- **Branch:** `chore/m4-close-out`
- **Needs:** M4.4 to M4.7b
- **Spec:** `docs/05-build-plan.md` M4 "Done when".
- **Build:** an end-to-end test on fixtures: a refund mail shows topic, order id, matched customer
  and refund record; a Knowledge question cites the right section; a retired document is never
  used. Update `docs/08-m4-plan.md` statuses.
- **Done when:** the three M4 checks pass in CI and once by hand on Ajit's laptop.
- **ADR:** not needed.

---

## M5 Decide and act

Safety note for M5: Ajit's real Gmail stays `draft_only` with the `gmail.readonly` scope
(ADR-0012). Every send test goes to Mailpit locally. Nothing here changes that without a new ADR
and Ajit's yes.

### M5.3 Outbox dispatcher, send caps and kill switch
- **Status:** todo
- **Branch:** `feat/m5-3-outbox-dispatcher`
- **Needs:** M5.2 and M4.8
- **Spec:** Developer Guide 9.12, CLAUDE.md rules 3 and 7, ADR-0012, `src/zyrox/effects/send_guard.py`.
- **Build:** `effect_outbox` written in the same transaction as the decision, with an idempotency
  key; the dispatcher loop (SKIP LOCKED, rate limit, daily cap, kill switch check before every
  send, back-off, dead rows to review); sends go to Mailpit locally.
- **Done when:** approving twice sends exactly once; the kill switch stops all sends within 5 s.
- **ADR:** needed (outbox table and dispatcher process).

### M5.4 Needs approval (S4) on the real API
- **Status:** todo
- **Branch:** `feat/m5-4-review-queue`
- **Needs:** M5.3
- **Spec:** `docs/03-api-contract.md` `/review-items/*`, `design/screens/Review.dc.html`.
- **Build:** list, detail with facts, documents and checks, approve (re-runs grounding on edited
  text, returns `grounding_failed` with the unmatched facts), reject, assign, count; optimistic
  `version` so two people cannot handle the same item; keyboard shortcuts A, E, R, J, K.
- **Done when:** the ₹42,990 refund waits in Needs approval and approving it sends once.
- **ADR:** not needed.

### M5.5 Rules and kill switch in Settings (S10)
- **Status:** todo
- **Branch:** `feat/m5-5-rules-kill-switch`
- **Needs:** M5.4
- **Spec:** `docs/03-api-contract.md` `/settings/kill-switch`, `/policies/*`,
  `design/screens/Settings.dc.html`, CLAUDE.md UI rules (risky actions).
- **Build:** the rules table and kill switch connected to the API; confirmation for risky actions;
  turning on auto-send or lowering a threshold needs a second admin's approval.
- **Done when:** one admin cannot turn on auto-send alone; the kill switch works from the screen.
- **ADR:** not needed.

### M5.6 M5 close-out check
- **Status:** todo
- **Branch:** `chore/m5-close-out`
- **Needs:** M5.1 to M5.5
- **Spec:** `docs/05-build-plan.md` M5 "Done when".
- **Build:** end-to-end tests for the four M5 checks, on fixtures and Mailpit.
- **Done when:** a simple refund question is auto-replied (to Mailpit) with correct facts; a
  ₹42,990 refund waits; double approve sends once; kill switch stops sends within 5 s.
- **ADR:** not needed.

### CLS-FIX Prompt rules v5 and action level for rule matches
- **Status:** done (PRs #63, #64, #65)
- **Branch:** `fix/classify-prompt-rules-action-level`
- **Plan:** `.claude/reports/cls-fix-plan.md` (split CLS-FIX-a prompt, CLS-FIX-b rules level + backfill, CLS-FIX-c eval options)
- **ADR:** not needed.

---

## Open questions for Ajit
1. M4.4: embeddings through Ollama `bge-m3` or a Python library?
2. M4.5: which demo customer data? (Suggested: a seeded local Postgres schema with invented
   customers and refunds.)
3. M5: the first intents allowed to move from draft to auto-send in a client pilot.
