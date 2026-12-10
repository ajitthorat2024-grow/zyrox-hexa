---
name: write-adr
description: Write a short Architecture Decision Record in docs/adr/ when a task needs a design change (new table, service, data store, dependency or changed default). Use before any code for that change.
argument-hint: "[short title]"
---

# Write an ADR: $ARGUMENTS

1. Find the next number: the highest `docs/adr/NNNN-*.md` plus one.
2. Copy `docs/adr/0000-template.md` to `docs/adr/NNNN-<short-name>.md`.
3. Fill it in, short and in plain English:
   - **Status:** `proposed` (only Ajit changes it to `accepted`).
   - **Date:** today.
   - **Context:** the problem, with numbers.
   - **Decision:** what we will do.
   - **Options considered:** at least two, and why they lost.
   - **Consequences:** what gets easier, what gets harder, what we must watch.
4. Stop and ask Ajit to accept it. No code for the change until he does.
