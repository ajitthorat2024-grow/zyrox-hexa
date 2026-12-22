# PR 9 QA tests (safety copy)

These are the QA tests for PR 9 (policy proposals), saved as .txt so the lint hooks skip them
(the code they test is not written yet). To resume: create branch feat/real-policy-proposals,
copy each file back to its real path (drop the .txt):
- policy-proposals-real.spec.ts -> apps/dashboard/e2e/
- test_migration_0026.py, test_policy_proposals_api.py -> tests/integration/
- test_policy_proposals_isolation.py -> tests/isolation/
- test_policy_proposals.py -> tests/unit/
Plan: docs/handoff/plans/plan-pr9-policy-proposals.md
