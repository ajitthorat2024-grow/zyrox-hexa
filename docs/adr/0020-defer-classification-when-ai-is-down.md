# ADR-0020: Defer classification when the AI is down

Status: accepted by Ajit 2026-12-12 (his request: failures should retry later, not be stored as Other); hourly-forever vs 24h cap left at default (forever), open for review. Date: 2026-12-12. Amends ADR-0013.

## Context
ADR-0013 says "nothing is dropped": when the model cannot be reached on the last attempt, `decide()` stores topic `Other`, `needs_person` and the flag `model_unavailable`. The row is stored with `on conflict do nothing`, so it is permanent. The queue retries with back-off 30/60/120/240 s (about 7.5 minutes, `max_attempts = 5`). A longer outage (the model was not installed in Ollama) filed 571 demo mails as `Other` for good, and they now look like real decisions of the AI.

## Decision
1. When the model is unreachable (`LlmUnavailable`), the classify job never stores a classification. Attempts 1 to 4 retry with the normal back-off.
2. After attempt 5 the job is not marked dead and does not store `Other`. It is put back to `pending` with `run_after` one hour ahead (`PARK_DELAY`) and `attempts = max_attempts - 1`, so it tries once an hour until the model answers. The queue does this through a new `DeferredError(delay)` in `src/zyrox/queue/jobs.py`; `fail()` handles it by setting `pending`, the new `run_after`, and `last_error` to the class name of the cause (`LlmUnavailable`). No mail text is stored.
3. The inbox list and detail gain an additive field `ai_state`: `done` or `waiting_for_ai`. It is `waiting_for_ai` when the message is `ready`, has no classification, and has a pending classify job whose `last_error` is `LlmUnavailable`. The screen says "Waiting for the AI". Topic stays empty, and such mail is counted under All only, never under "Needs you".
4. Unchanged: fake mode (`no_model`) still stores `Other` + `needs_person` with flag `no_model`; invalid model output and prompt-injection detection still end in `Other` + `needs_person`; the phrase-rule and fast-ML tiers answer before any model call and are not affected.
5. No migration, no new table, no new column. The state is derived from existing `messages`, `classifications` and `jobs` rows.

## Open for review
Hourly retry forever was chosen over a cap (for example 24 hours, then `dead` with an alert). It is the safer default because no mail is lost or mislabelled; a cap can be added later without changing this design.

## Consequences
- Amends ADR-0013: the `model_unavailable` flag and the "store Other after the last attempt" rule no longer apply. Existing rows that carry the flag stay as they are; re-queueing them is a separate local tool (`scripts/reclassify`, flag `--only-unreachable`).
- No conflict with ADR-0018: the fast-ML tier still answers first and only decides when it is confident.
- During a long outage, mail that needs the model waits instead of reaching a person. This is intended; the count of waiting mail should be shown on the ops screen later.
- The API change is additive; `docs/03-api-contract.md` and `openapi.json` are updated with the code.
- Tests that expect `model_unavailable` are changed with the code; no test is loosened.

## Known edge case (reviewer note, follow-up)

`jobs_reap` (migration 0004) marks a running job `dead` when `attempts >= max_attempts`. A parked job is re-claimed with `attempts == max_attempts`, so if a worker crashes during an hourly retry the reaper would mark that job dead and the mail would stay unclassified without the "Waiting for the AI" state. Nothing is mislabelled or leaked. Fixing it needs a migration, so it is a separate follow-up. `decide()` also still accepts an unused `final_attempt` argument, to be removed in a later cleanup.
