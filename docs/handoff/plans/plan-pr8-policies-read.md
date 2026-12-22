# PR 8 plan: real GET /policies/current (`feat/real-policies-read`)

## Goal
In real mode, the Settings rules list shows the tenant's active policy version instead of a stub, readable by any signed-in role.

## Spec
- `docs/03-api-contract.md` Settings (S10) and "Added while building" (`pending` field).
- `docs/adr/0028` points 1 and 9. `docs/adr/0025` and `docs/04-data-model.md` "Policy versions": table `policies` already exists (migration 0023, RLS, `version`, `doc jsonb`, `active`).
- Code: `src/zyrox/policy/{loader,store}.py`, `policies/default.yaml`, `apps/api/stubs.py` line 150, `apps/api/schemas.py` (`Policy`, `TopicRule`, `Money`), `apps/api/settings_routes.py` (pattern: `IdentityDep`, `tenant_session`).
- Dashboard: `settings/page.tsx` already uses `GET /api/v1/policies/current`; no UI change.

## Design check
No ADR needed, and no migration, table, dependency or changed default. The ADR-0028 `policy_proposals` table is PR 9.

## Interfaces
`GET /api/v1/policies/current` -> `s.Policy` (unchanged schema):
`{version:int, topics:[{topic, mode:"draft|person", min_confidence:float, max_amount:{amount:"25000", currency:"INR"}|null}], pending:null}`.
- Auth: `IdentityDep` (any signed-in role). 401 when signed out. Remove the stub line and add the route in `apps/api/settings_routes.py`, or a new `policy_routes.py` and register it like the other routers.
- New pure helper `zyrox.policy.store.read_policy(session) -> tuple[int, PolicyDoc]`. It selects `where active`; if no row, it returns `load_policy(DEFAULT_FILE)` in memory and writes nothing.
- New mapper `policy_to_topics(doc) -> list[TopicRule]` in the route module:
  - Each `doc.topics` entry maps to `topic`, `mode` and `min_confidence` (null becomes 1.0, the strictest).
  - `max_amount` becomes `Money(amount=str(Decimal), currency=doc.currency)`. Keep the `Decimal` all the way and format with `format(d, "f")`, never float.
  - Each `sensitive_topics` entry not already in `topics` is appended as `mode="person"`, `min_confidence=1.0`, `max_amount=None`.
  - Order is stable: topics in file order, then sensitive topics.
- `pending` is always `null` until PR 9.

## Decisions (defaults, log in docs/decisions-log.md)
1. **No row: return the file defaults as v1 without writing.** The alternative, `ensure_policy` on a GET, would write on a read. It would also need an INSERT grant and RLS write path in a read request, and a GET would then have a side effect. The first compose job already seeds the row idempotently via `ensure_policy`. A tenant who has never composed sees v1, which is the same content. It is reversible and changes no data.
2. Null `min_confidence` is shown as 1.0 (stricter; the schema field is required).
3. The topic names shown are the policy file's names ("Refunds", "Orders", "Complaints"), not the mock's. Real mode shows the real rules. The mock seed is left alone.
4. Refund limit 25,000 INR and min_confidence 0.85 are Ajit's decided defaults and are read from the file, not hard-coded.

## Acceptance tests
Backend (`tests/integration/test_policies_read_api.py`):
1. A tenant with no `policies` row gets 200, `version` 1, Refunds `max_amount` `{"amount":"25000","currency":"INR"}`, `min_confidence` 0.85, and `pending` null.
2. The GET writes nothing: the `policies` row count is still 0 afterwards (no seeding on read).
3. With an active row at version 3 (and an inactive v2), the response is version 3 with that doc's topics.
4. `max_amount` is a JSON string, never a float (for example "25000", not 25000.0).
5. Sensitive topic Complaints appears as `person`, `min_confidence` 1.0, no amount, and is not duplicated if also in `topics`.
6. Roles admin, supervisor, agent and viewer all get 200. No session gives 401.
7. `auto_send` is never returned.
8. Response and logs hold no mail text (ids and rule values only).

Isolation (`tests/isolation/test_policies_isolation.py`, extend):
9. Tenant A's v5 row is invisible to tenant B's GET. B (with no row) gets the v1 defaults, not A's data.

Unit (`tests/unit`):
10. `policy_to_topics` keeps `Decimal` precision (for example "25000.50") and the order is stable.

Playwright: no UI change. Run the existing settings spec on mocks; it must stay green. Add a real-mode e2e only if one already exists for other real screens.

## Steps
1. `read_policy` in `store.py`, with unit and integration tests (~15 lines).
2. Mapper and route, delete the stub, register the router (~45 lines).
3. `make openapi` (the schema is unchanged, so it should be a no-op), update `docs/03-api-contract.md` with a one-line note ("no row: defaults as v1, nothing written; `pending` null until proposals"), then the decisions-log entry (~10 lines).
Total about 70 source lines plus tests.

## Risks and open questions
- Does the "legacy" real-mode client send `topic` names that PR 9's proposal validation must accept? PR 9 must validate against the same names (the file's topic names). The default is to use the file names.
- A tenant who has never composed sees v1, but a PR 9 proposal needs a real base row. PR 9 should call `ensure_policy` when it writes. Noted for PR 9.
- No pricing, privacy or client-promise questions. No STOP items.
