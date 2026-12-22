# Runbook: back up this laptop and set up a new one

Two scripts do the work. Both live in `scripts/laptop/`.

- `backup.ps1` makes one encrypted backup and stores it in the **private** repository `hexa-backup`.
- `bootstrap.ps1` sets up a brand-new Windows 11 laptop from that backup.

## The privacy rule

- The backup archive is encrypted with a passphrase. It goes **only** to the private repository
  `ajitthorat2024-grow/hexa-backup`.
- The public repository `ajitthorat2024-grow/zyrox-hexa` never receives data. `pack.py` asks GitHub whether
  the target is private and refuses to push if it is public, unknown, or the public repo (ADR-0012).
- Unencrypted work files are kept in a private temp folder and wiped afterwards. The repo ignores
  `zyrox-backup-work/`, `scripts/laptop/.work/`, `*.gpg`, `*.tar.gz` and `*.part0*`.

## The passphrase (read this)

The passphrase is the only key. **If you lose it, the backup cannot be opened and the data is gone.**

- Choose a long passphrase (four or more random words), and save it in your password manager now.
- Never put it in the repo, in a file in a repo folder, in chat, or in a script argument.
- gpg asks for it when you back up (twice) and when you restore. Nothing stores or prints it.

## What is in the backup

| Item | How |
| --- | --- |
| Postgres databases `platform` and `demo_customers` (all tables and rows, plus database roles) | `pg_dump` taken at one moment, with row counts from the same moment |
| Object store (the `zyrox_s3data` volume: raw mail, files) | tar of the volume |
| `.env`, `.secrets/` (including the Google OAuth app and Gmail token), `local-mail/`, `infra/local/prometheus/metrics_token`, other git-ignored local files | copied as-is, never read or printed |
| Local-only notes: `.vscode/`, `apps/dashboard/AGENTS.md`, `docs/demo-checklist.md`, `docs/design/`, `docs/metrics-snapshot.md`, `.claude/reports/` | copied |
| The git repository (`git bundle --all`): unpushed branches and every stash entry (including the PR 9 QA tests) | bundle |
| Claude memory folder for this repo (if it exists) | copied |
| `MANIFEST.json` | file names, sizes, SHA-256 of every file, tool versions, git HEAD, Ollama model names, Docker image digests, row and object counts. No content. |

## What is NOT in the backup (it is rebuilt)

Valkey chat sessions, Prometheus metrics and Grafana data, the `platform_test` database (made by
`uv run python -m scripts.test_db`), caches, `node_modules`, `.venv`, `.next`, Docker images and Ollama
models (downloaded again; the model names are in the manifest).

The object store is copied while it runs. For a perfectly quiet copy, stop `docker compose stop s3` for a
minute before backing up (optional).

## Make a backup

1. Start Docker Desktop and make sure the stack is up (`docker compose ps`).
2. In PowerShell, from the repo folder (a Git Bash window is a good fallback if the passphrase prompt does not appear):

   ```
   .\scripts\laptop\backup.ps1
   ```

3. Type the passphrase when gpg asks (twice).
4. The script checks Docker, gpg and your GitHub sign-in, updates `..\hexa-backup`, builds the archive,
   copies it there, checks the repository is private, commits `backup: encrypted archive <time>`, keeps the
   newest 3 archives, pushes, then **verifies** the new archive: decrypts it, checks every SHA-256, restores
   the database into a scratch database `platform_verify`, compares row counts, and drops the scratch database.
5. Look for `BACKUP OK and verified`. Anything else: do not rely on the backup.

Archives over 90 MB are split into `.part001`, `.part002` ... (GitHub refuses files over 100 MB). Restore
joins them again by itself.

By hand: `python scripts/laptop/pack.py backup --out <folder>`, `verify <archive>`, `restore <archive> --repo <path>`.
All have `--dry-run`. For tests only, the passphrase can come from a file named in `ZYROX_BACKUP_PASSPHRASE_FILE`.

## Set up a new laptop

1. Install Windows updates. Sign in to Windows with your normal account (not an administrator shell).
2. Open PowerShell and get the script on its own. Pick one:
   - Download `bootstrap.ps1` in a browser from the public repo (branch `develop`, folder `scripts/laptop`), or
   - `winget install GitHub.cli`, `gh auth login`, then `gh repo clone ajitthorat2024-grow/zyrox-hexa`.
3. Look first, change nothing:

   ```
   powershell -ExecutionPolicy Bypass -File .\bootstrap.ps1 -Check
   ```

4. Run it for real:

   ```
   powershell -ExecutionPolicy Bypass -File .\bootstrap.ps1
   ```

   It installs Git, GitHub CLI, Python 3.12, uv, Node LTS, pnpm, Docker Desktop, Ollama (and VS Code if missing);
   signs in to GitHub; clones the code (branch `develop`) to `C:\Users\<you>\zyrox-platform` and the private backup repo
   next to it; asks which archive (Enter = newest); restores it; runs `uv sync` and `pnpm install`; pulls the Ollama
   models; starts Docker Compose; runs `alembic upgrade head` and the test database setup; then runs a smoke check.
5. It is safe to run again at any time. If it stops, read the message, fix that one thing, and run it again.
6. At the end it prints the three start commands:

   ```
   uv run uvicorn apps.api.main:app --reload --port 8000
   .venv\Scripts\python.exe -m apps.worker
   cd apps\dashboard; $env:NEXT_PUBLIC_API_MOCKING='off'; pnpm dev
   ```

   Then open http://localhost:3000. Health check: http://127.0.0.1:8000/healthz.
7. Restore the stash with the PR 9 QA tests: it is put back automatically when the new clone has no stash
   (`git stash list` shows "restored from laptop backup"). Local branches that existed only on the old laptop are recreated.

## Things the script cannot do for you

- **Docker Desktop first start**: accept the licence, let it enable WSL2, and restart Windows if it asks. Then run the script again.
- **A restart after installs**: a new PowerShell window is needed so Windows sees the new tools. The script tells you.
- **GitHub login**: a browser window opens; you approve it.
- **Google OAuth app and Gmail token**: they are inside the archived `.secrets/` and come back with the restore.
  If Google asks you to sign in again, repeat the Gmail connect step in the dashboard. Mailboxes stay `draft_only`.
- **The passphrase**: only you have it.
- **Big downloads**: Docker images and Ollama models take time and disk (several GB).

## If `gh auth login` fails

- Run `gh auth status` to see what it thinks. Run `gh auth logout` then `gh auth login --web` again.
- Browser did not open: copy the one-time code and the URL it prints, open the URL yourself.
- Behind a work proxy or no browser: create a fine-grained token with read and write access to the two repos
  (`zyrox-hexa`, `hexa-backup`) and run `gh auth login --with-token` (paste it; do not save it in a file).
- Then run `bootstrap.ps1` again.

## Rollback and recovery

- `restore` never overwrites an existing file or a database that already has tables, unless you add `--force`.
  Re-running it is safe.
- A wrong passphrase or a damaged archive stops at the decrypt or checksum step before anything is changed.
- To go back to a clean local database: `docker compose down -v` deletes the volumes (this deletes data; restore
  from the archive afterwards).
- Older backups stay in the private repo's git history and the newest 3 stay in its working folder.
- If the backup passes `verify` but the new laptop looks wrong, run `restore --dry-run` to see what it would do.

## Before you hand in the old laptop

1. Run `backup.ps1` and see `BACKUP OK and verified`.
2. Check that the archive appears in the private repo on GitHub (`hexa-backup`).
3. Confirm the passphrase is in your password manager and you can read it.
4. Only then wipe or hand in the laptop.
