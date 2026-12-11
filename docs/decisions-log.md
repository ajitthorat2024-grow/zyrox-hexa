# Decisions log

Autonomous runs (`/run-task auto`) log every open question here instead of stopping, together with
the safest default they chose. Ajit reviews this file in the final `develop` to `main` PR and can
overrule any entry. Questions about pricing, privacy or data, and client-facing promises are never
logged and defaulted: the run stops and asks.

One entry per decision, newest last. Names and counts only, never mail text or addresses.

| Date | Task | Question | Default chosen | Why this is the safest | Status |
| --- | --- | --- | --- | --- | --- |
| 2026-12-11 | M4.4b-followups | Reviewer note A4: 'a blocked topic with one example is not a class'. Drop it from the fit, or keep it blocked? | Keep it in blocked (never answered by the fast tier); only the report wording and a pinning test change. | Dropping it from the fit could let the model confidently route action_needed-type mail to another topic. Keeping it blocked is the stricter rule and changes no data. | accepted by Ajit 2026-12-11 |
