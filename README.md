# MailDesk AI build pack: start building with Claude Code

Everything Claude Code needs to build the MailDesk AI Email + AI ChatBot app, in one folder. Copy it into the root of a new, empty repository and start.

## What is inside

| Path | What it is | Read it when |
| --- | --- | --- |
| `CLAUDE.md` | Rules and context Claude Code reads in every session | Always (Claude Code loads it by itself) |
| `docs/01-product-spec.md` | Roles, v1 scope, features and acceptance tests for each of the 10 screens | Before building any screen |
| `docs/02-ui-spec.md` | Colours, fonts, spacing, layout, components, routes | Building the dashboard |
| `docs/03-api-contract.md` | Every dashboard and chat API endpoint | Building API or screens |
| `docs/04-data-model.md` | Screen to table map, new tables needed (with SQL) | Writing migrations |
| `docs/05-build-plan.md` | 10 milestones, each with a ready-to-paste Claude Code prompt and "done when" checks | Every time you start a milestone |
| `docs/adr/` | Template for design-change records | When the frozen design must change |
| `design/tokens.css`, `tokens.json` | Design tokens | Dashboard setup (M2) |
| `design/screens/*.dc.html` | The 10 screen designs as HTML (exact sizes, copy, sample data) | Matching the look |
| `reference/` | Frozen HLD, executive summary, Developer Guide, connector design and diagrams | Backend work |

## How to start (about 15 minutes)

1. Create a new private GitHub repository, for example `zyrox-platform`.
2. Copy everything in this folder into the repository root and commit: `git add . && git commit -m "docs: build pack"`.
3. Open the folder in Claude Code (terminal, desktop app or claude.ai/code).
4. First message to Claude Code:
   > Read CLAUDE.md and every file in docs/. Summarise the product in five lines and list anything unclear. Then start milestone M0 from docs/05-build-plan.md: make a plan first and wait for my OK.
5. After each milestone, open the running dashboard next to the design canvas and compare.

## Before you start, decide

The four open questions at the end of `docs/01-product-spec.md` (money limits, who sees AI Ops cost, product name on screens, Hindi in v1). Claude Code will ask if they are still open.

## Run it on your laptop

Needs Git, [uv](https://docs.astral.sh/uv/), Node 22+, pnpm 10, make and Docker. On Windows use WSL2
and keep the repository inside the Linux file system (Developer Guide chapter 5).

```
cp .env.example .env
make install          # Python and dashboard packages
uv run pre-commit install
make up               # Postgres + pgvector, Valkey, Mailpit
make migrate
make api              # http://localhost:8000/healthz
make worker           # in a second terminal
make dash             # http://localhost:3000, in a third terminal
make lint test-fast   # before you say a task is done
```

New laptop? Run `scripts/laptop/bootstrap.ps1` in PowerShell: it installs the tools, restores your
encrypted backup and starts everything. Back up with `scripts/laptop/backup.ps1`.
Plain-English steps: `docs/runbooks/new-laptop.md`.

MinIO is not started yet: see `docs/adr/0002-local-s3-image.md`.
The database roles are created only when the volume is first made. To recreate them, run
`docker compose down --volumes` (this deletes local data).

## Signing in for real

`pnpm dev` signs in against the real API (`NEXT_PUBLIC_API_MOCKING=auth`); the other screens still
show sample data until their part of the backend is built. You need the database and the API:

```
make up migrate       # Postgres and the tables
make seed             # creates admin@zyrox.local: you choose the password, then scan the QR code
make api              # http://localhost:8000
cd apps/dashboard && pnpm dev    # http://localhost:3000
```

Admins must set up an authenticator app (Google Authenticator, Authy, 1Password) the first time.
Google sign-in stays hidden until `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET` are set.

Browser tests (once: `pnpm exec playwright install chromium`):

```
make e2e              # all screens on sample data, no server needed
make e2e-real         # real sign-in against the API and database (make up migrate first)
```

## The dashboard on its own (demo mode)

The screens also run without Docker or the backend, on sample data served in the browser:

```
cd apps/dashboard
pnpm install
pnpm dev:demo         # http://localhost:3000
```

Sign in with `neha@acme-retail.example` (admin), `rahul@` (agent), `priya@` (reviewer) or `amit@`
(supervisor), any password and any 6-digit code. Changes reset when you reload the page.

Modes of `NEXT_PUBLIC_API_MOCKING`: `on` everything is sample data, `auth` sign in is real,
`off` (the default for a production build) everything is real.
