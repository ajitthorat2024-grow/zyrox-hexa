---
name: open-pr
description: Commit the finished task on its feature branch, push it and open a pull request with the repo's template. Never merges, never pushes main. Use when gates pass and review approves.
argument-hint: "[task-id]"
---

# Open the PR for $ARGUMENTS

1. **Branch check.** `git branch --show-current` must be a `feat/`, `fix/`, `chore/` or `docs/` branch, never `main`. If you are on `main`, create the branch from the task in `plan.md`: `git switch -c feat/<id>-<short-name>`.
2. **Look at what will go in.** `git status` and `git diff --stat`. Nothing from `.env`, `.secrets/`, `local-mail/`, `.claude/reports/` or any `.eml/.mbox` outside `tests/fixtures/emails/`. Add files by name or folder (`git add src/zyrox/customer tests/...`), not with `git add -A` blindly.
3. **Commit** in small logical commits, message style `area: what changed` (for example `customer: identity resolver by sender and order id`). No mail text, names or addresses in messages. Never `--no-verify`: if pre-commit fails, stop and report it.
4. **Push the branch:** `git push -u origin <branch>`.
5. **Open the PR** with the GitHub CLI if it is installed:
   ```
   gh pr create --base main --head <branch> --title "<M4.5: short title>" --body-file .claude/reports/<task>-pr.md
   ```
   Write the body file first, following `.github/pull_request_template.md`:
   - **What and why**: 3 to 5 lines, plain English, link the plan task and any ADR.
   - **How it was checked**: tick the boxes truthfully, and paste the gate table from `.claude/reports/gates-latest.md`.
   - **Not tested**: be honest (for example "live Gmail not tried by the agent").
   Then `gh pr edit <n> --add-assignee @me`.
   If `gh` is not installed, give the compare link printed by `git push`, and the body text, so Ajit can open the PR in the browser.
6. **Never merge in manual mode.** Ajit reviews and merges. In autonomous mode (`/run-task auto`) the base is `develop` and the merge rules in the run-task skill apply; the PR into `main` is never merged by an agent. Report the PR link and `gh pr checks <n>` once CI has started.
