---
name: plan-milestone
description: Break a whole milestone (for example M5) into small tasks in plan.md, each with spec references, needs, acceptance checks and a branch name. Use when a milestone has no tasks in plan.md yet.
argument-hint: "[milestone, e.g. M5]"
disable-model-invocation: true
---

# Plan milestone $ARGUMENTS

Use the `planner` subagent with this job:

1. Read `docs/05-build-plan.md` for milestone $ARGUMENTS (starter prompt and "Done when"), the matching Developer Guide chapters, `docs/03-api-contract.md`, `docs/04-data-model.md` and the ADRs.
2. Split it into tasks of **one PR each** (under ~400 changed lines), ordered by risk: plumbing and tables first, then logic, then screens.
3. Add one section per task to `plan.md` in the same format as the existing tasks: id, title, status `todo`, branch, needs, spec, build, done when, ADR.
4. Mark tasks that need an ADR. List open business questions for Ajit at the end of the milestone section.

Then show Ajit the new task list and wait for his OK before running any task.
