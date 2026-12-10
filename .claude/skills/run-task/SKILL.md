---
name: run-task
description: Run one task from plan.md end to end with the agent team (plan, tests, code, gates, fix loop of at most 3 tries, review, branch and PR). Use when Ajit says "run task M4.5", "run milestone task X" or "do the next task".
argument-hint: "[task-id, e.g. M4.5, or 'next']"
arguments: [task]
---

# Run task $task with the agent team

You are the **lead**. You do not write code yourself; you hand each job to the right subagent, pass along what it needs, and keep score. Ajit is the only person who approves design changes and merges into `main`.

If `$task` is empty or `next`, pick the first task in `plan.md` whose status is `todo` and whose "Needs" tasks are all `done`.

## Steps

1. **Check the start.** `git status` must be clean and `git fetch origin` done. Start from fresh main: `git switch main && git pull`, then `git switch -c <branch>` with the branch name from the task in `plan.md`. If the working tree is not clean, stop and ask Ajit.
2. **Plan.** Use the `planner` subagent with the task id. Read `.claude/reports/$task-plan.md`.
   - If it says **ADR needed**: use the `write-adr` skill to write the ADR as `proposed`, then **stop and ask Ajit** to accept it. Do not continue until he says yes.
   - If it lists **open questions** about business rules: stop and ask Ajit.
3. **Tests first.** Use the `qa` subagent with the task id. It writes tests from the spec and the plan.
4. **Code.** Use the `coder` subagent with the task id and the list of QA test files.
5. **Test.** Use the `tester` subagent. It runs `uv run python -m scripts.run_gates --full` and replies `GATES: PASS` or `GATES: FAIL`.
6. **Fix loop, at most 3 tries.** While the tester says FAIL:
   - Increase the counter and write it in `.claude/reports/$task-plan.md` as `Fix attempts: n/3`.
   - Give the coder the tester's reply and `.claude/reports/gates-latest.md`. Then run the tester again.
   - If the tester finds a behaviour with no test, ask `qa` for the missing test first.
   - **After the 3rd failed try, stop.** Tell Ajit in plain English: what fails, what was tried three times, what you think the cause is, and two options. Wait for his answer. Never "fix" by skipping or loosening tests.
7. **Review.** Use the `reviewer` subagent. If it says CHANGES NEEDED, send the must-fix list to the coder, then tester again (this counts as a fix try).
8. **Ship to a branch.** When tester says PASS and reviewer says APPROVE, use the `devops` subagent. It commits, pushes the feature branch and opens the PR. It never merges.
9. **Close out.** Change the task's status in `plan.md` to `in review (PR #n)` yourself, then ask `devops` to commit and push that one line on the same branch. Then give Ajit a short summary:
   - the PR link,
   - what was built, in 3 lines of simple English,
   - the gate results table,
   - the "Done when" check from `plan.md` that **he** should try by hand (for example "send a refund mail to the test inbox and open it in Inbox").

## Rules for the whole run
- One task = one branch = one PR, under ~400 changed lines. If the planner splits the task, run the parts one after another, each with its own PR.
- No real mail text, names or addresses in any message, file, commit or PR (ADR-0012).
- Do not start a task whose "Needs" are not merged.
- If anything asks for a permission you do not have (a push to main, a merge, reading `.env`), that is a rule, not a bug. Stop and tell Ajit.
