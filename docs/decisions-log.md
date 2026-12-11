# Decisions log

Autonomous runs (`/run-task auto`) log every open question here instead of stopping, together with
the safest default they chose. Ajit reviews this file in the final `develop` to `main` PR and can
overrule any entry. Questions about pricing, privacy or data, and client-facing promises are never
logged and defaulted: the run stops and asks.

One entry per decision, newest last. Names and counts only, never mail text or addresses.

| Date | Task | Question | Default chosen | Why this is the safest | Status |
| --- | --- | --- | --- | --- | --- |
| 2026-12-11 | M4.4b-followups | Reviewer note A4: 'a blocked topic with one example is not a class'. Drop it from the fit, or keep it blocked? | Keep it in blocked (never answered by the fast tier); only the report wording and a pinning test change. | Dropping it from the fit could let the model confidently route action_needed-type mail to another topic. Keeping it blocked is the stricter rule and changes no data. | accepted by Ajit 2026-12-11 |
| 2026-12-11 | M4.4c | D1: do topic confirmations (not only changes) queue a retrain? | Yes, any saved topic label queues one debounced retrain. | More labels only improve the model; the job is deduped and delayed, so cost is bounded. Reversible. | open for review |
| 2026-12-11 | M4.4c | D2: a correction saved while the retrain job runs. | Dropped by the dedupe key; it is picked up by the next correction's job. | Never runs two trainings at once; the advisory lock stays the backstop. | open for review |
| 2026-12-11 | M4.4c | D3: live eval of `ml` is optimistic (the model saw those labels). | Print a one-line note beside the ml line; do not add the stored CV accuracy. | Honest label, no new number to misread. | open for review |
| 2026-12-11 | M4.4c | D4: live eval with a vector from another embedding model. | Skip the fast tier and use the LLM. | Same rule as serving; stricter. | open for review |
| 2026-12-11 | M4.4c | D5: a retrain that scores below the bar. | Store it inactive; the previous active version keeps serving (existing 4b rule). | Keeps the last good model. | open for review |
| 2026-12-11 | M4.4c | D6: intent-only corrections. | Do not trigger a retrain. | The model predicts topic; fewer jobs. | open for review |
| 2026-12-11 | M4.4c | D7: handler `train` opens its own session while the queue's session is open. | Leave as is (how the queue already works). | No design change; noted only. | open for review |
| 2026-12-11 | M4.4c | D8: the 'optimistic' note beside ml also prints in stored mode, where ml rows are not optimistic (reviewer nice-to-have). | Leave as is (internal CLI report); follow-up: print it for live runs only via a report flag. | Harmless wording on an internal report; a flag needs a test change beyond this PR's scope. | open for review |
