# ADR-0022: Eval run history

Status: accepted (by Ajit's request for this task). Date: 2026-12-13. Extends ADR-0017 and ADR-0015.

## Context
`eval_runs` (ADR-0017) keeps only the number of labelled messages and the accuracy of each `classify_eval` run. Runs cannot be compared, so a prompt or model change cannot be judged from the table. The numbers that matter (per label source, per topic, per tier, the most common mistakes) are printed and then lost.

## Decision
1. Extend the existing `eval_runs` table (migration 0020, additive). New columns: `model`, `prompt_version`, correct and total for each label source (`human`, `synthetic`, `held_out`), `flagged`, `avg_seconds`, `by_method`, `per_topic`, `confusion` (top 10 wrong pairs), and `source` (`live` or `backfill`).
2. Counts only. Topic names, tier names and numbers. Never a subject, address or body. The model name is a model tag, not personal data.
3. A partial run (`--only-method` or `--sample`) is never saved. No partial flag column.
4. `run_row` (pure) and `save_run` in `zyrox.classify.evaluation` build and insert the row. `scripts/classify_eval.py` uses them.
5. `scripts/backfill_eval_runs.py` adds the two runs of 2026-12-13 once, with `source = 'backfill'`, safe to repeat (unique index on tenant and time for backfill rows).
6. `ops_stats()` is unchanged: it still reads the latest `accuracy` and `labelled`.
7. Retention: the daily purge (`zyrox.retention`) does not touch `eval_runs`. Rows are tiny and counts only, so they are kept.
8. The API endpoint and dashboard chart are a separate PR. The chart is drawn with inline SVG; a chart library would need its own ADR.

## Consequences
- No new table, service or store. RLS and the `tenant_isolation` policy on `eval_runs` stay as they are.
- Old rows keep nulls and zero counts and show "No data" in the UI.
- Backfilled times are approximate and the page says "Added from earlier results".
