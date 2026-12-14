# ADR-0027: Product display name is MailDesk AI

- **Status:** accepted by Ajit 2026-12-14
- **Date:** 2026-12-14

## Context
The product has shown several names ("ZYROX", "Zyrox Hexa"). Ajit chose one name for everything people read.

## Decision
- The display name is **MailDesk AI** on every screen, in the API title, in docs, design files, test text and future email text.
- The package, folder, env var, bucket, docker and repo names stay `zyrox` for now (`src/zyrox`, `ZYROX_*` env names, the `zyrox-local` bucket). They are not shown to people.
- Docs and design files lose the old names and the logo. There is no logo and no favicon image; the title is plain text.
- The Google consent screen name is unchanged until Ajit edits it by hand in Google Cloud. Docs say so; code cannot change it. It may need Google re-verification.
- Existing 2FA authenticator labels keep the old issuer. Users do not need to re-enrol.
- Grafana: only the dashboard title changes ("MailDesk AI Ops"). The file name and uid stay.
- Dated answers in the product spec and older ADRs are kept as history; a new dated answer records the change.
- The first line of each `.claude/agents/*.md` file uses the new name (approved by Ajit); the file names stay.

## Consequences
A guard test (`tests/unit/test_display_name_guard_docs.py`) fails if an old display name returns to the docs or design files. Renaming the code names later needs a new ADR.
