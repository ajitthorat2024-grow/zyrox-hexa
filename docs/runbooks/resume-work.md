# Resume the build on another laptop

Claude Code does **not** carry a conversation from one laptop to another. A new laptop starts a fresh
session. What carries over is what is written down: this repo, the plans in `docs/handoff/`, the
decisions in `docs/decisions-log.md`, and (through the encrypted archive) your Claude memory folder.
This page is the hand-over note. Read it first, then follow "Start a new session" below.

Written 22 Dec 2026. State: `develop` includes PRs up to #117.

## Start a new session

1. Set up the laptop with `docs/runbooks/new-laptop.md` (one script, restores data from the private
   `hexa-backup` repo; you need the archive passphrase from your password manager).
2. Open a terminal in the repo folder and start Claude Code there.
3. Say: **"Read CLAUDE.md and docs/runbooks/resume-work.md, then continue with the next step."**
   Claude reads the rules, this note and the plan, and carries on. No other context is needed.
4. If the stash of unfinished PR 9 tests is wanted: the restore brings back the git bundle; run
   `git stash list` to see "WIP PR9 QA tests (policy proposals)", then
   `git checkout -b feat/real-policy-proposals` (from `develop`) and `git stash pop`.
   If the stash is missing, the PR 9 plan is in `docs/handoff/plans/plan-pr9-policy-proposals.md` and
   QA can write the tests again.

## Where things stand

Merged into `develop` (one PR per task, squash-merged, 7 CI checks green each):

| PR | What |
| --- | --- |
| #105 to #109 | review list, connectors catalog and users list, overview stats, ADR-0028 to 0032 |
| #110 | real kill switch and data settings |
| #111 | real users invite / role change / remove (invite link cannot be used yet: PR 3b below) |
| #112 | escalate to a person, AI health (also a CodeQL ReDoS fix in the PII masking code) |
| #113 | Needs approval detail view (live-filled draft) |
| #114 | audit log list and CSV export |
| #115 | trace view from audit events |
| #116 | current policy read (default policy as v1 when no row) |
| #117 | new-laptop setup (encrypted backup, bootstrap script) |

**In progress / next:** PR 9 `feat/real-policy-proposals` (policy proposals, needs migration 0026):
plan done (`docs/handoff/plans/plan-pr9-policy-proposals.md`), QA tests written but not committed
(they are in the stash above). Next is the coder, then gates, review, PR.

**Still to do (in order), from `docs/handoff/plans/remaining-work-plan.md`:**
PRs 10 to 15 (customer sources write, channel accounts, API key, chats read and actions, cleanups),
PR 3b (accept-invite endpoint and page, so invite links work), PRs 16 to 21 (knowledge base,
attachments; PRs 19 and 20 need their ADRs first), PRs 28 then 22 to 27 (hardening, outbox,
dispatcher, approve/reject, rules and kill-switch screen, M5 close-out), optional Tier 3 last.
At the very end: open ONE PR `develop` to `main` and do not merge it.

## How work is done (the agent team)

One task is one branch, one PR into `develop`. The lead (the main Claude session) does not write
code. Steps: planner writes a plan to `.claude/reports/`; QA writes failing tests from the spec;
coder makes them pass; the full gates run on a quiet machine; reviewer reads the diff; devops
commits, pushes and opens the PR; the lead merges only when ALL of these hold: a fresh
`.claude/reports/gates-latest.md` says `Mode: full. Result: **ALL PASSED**` (check its time),
the reviewer said APPROVE, and `gh pr checks N` shows all 7 checks passing. At most 3 fix rounds
per task, then stop and ask Ajit. Merge with `gh pr merge N --squash`, delete the remote branch,
`git checkout develop; git pull --ff-only`, delete the local branch.

Never: push to `main`, force push, `--no-verify`, read `.env`/`.secrets/`/`local-mail/`, put real
mail text in the repo, commit data or secrets (the repo is PUBLIC).

## Commands and Windows gotchas

- There is no `make`. Full gates: `uv run python -m scripts.run_gates --full` (about 45 minutes; do
  not run it while the dashboard dev server or worker is running, and keep the laptop awake).
- `uv` is at `C:\Users\Ajit\AppData\Roaming\Python\Python313\Scripts`; in Git Bash run
  `export PATH="$PATH:/c/Users/Ajit/AppData/Roaming/Python/Python313/Scripts"` in the SAME command
  as `uv`, `git commit` (the mypy hook uses it) or the gates.
- Pre-commit ruff wants `from apps...` and `from zyrox...` imports in ONE block, no blank line.
- Regenerate the API client by hand: `.venv/Scripts/python.exe -m scripts.export_openapi`, then
  `pnpm openapi` in `apps/dashboard`, then `git add openapi.json apps/dashboard/src/api/schema.ts`.
- Start services: API `uv run uvicorn apps.api.main:app --reload --port 8000`; worker
  `.venv/Scripts/python.exe -m apps.worker`; dashboard in real mode
  `cd apps/dashboard; $env:NEXT_PUBLIC_API_MOCKING='off'; pnpm dev`. Stop old copies first
  (several stale copies can hide new routes); after a migration run `uv run alembic upgrade head`.
- Playwright builds into `apps/dashboard/.next` and breaks the dev server; restart it afterwards.
- Local-only files that must never be committed: `.vscode/`, `apps/dashboard/AGENTS.md`,
  `docs/demo-checklist.md`, `docs/design/`, `docs/metrics-snapshot.md`.

## Standing decisions from Ajit

- Take the recommended option for every choice and log it in `docs/decisions-log.md`; do not ask
  (Ajit was asleep). Defaults flagged "Ajit to confirm" are listed there and in the final PR.
- Refund limit 25,000 INR, minimum confidence 0.85. Mailboxes are `draft_only`; nothing sends
  except through the outbox dispatcher (M5).
- Held for Ajit: Dependabot PRs #94 to #98; the classification evaluation (needs his demo start
  time) and the prompt v6 decision; the "Ajit to confirm" items (admin grant by invite, masked
  escalate reason visible to all roles, raw customer email in the review detail, audit search stored
  only as used/not used, customer shown as id only in traces, retention range 7 to 90).
- Known follow-ups: PR 15 cleanups (listed in `docs/handoff/plans/remaining-work-plan.md`), PR 24
  must refuse approval server-side for unavailable and person-mode items, the retention purge does
  not clamp stored values above 90 days yet.
