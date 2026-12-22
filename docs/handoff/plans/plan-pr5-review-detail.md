# PR 5 plan: real `GET /review-items/{id}` (branch `feat/real-review-detail`)

## Goal
The Needs approval detail pane shows the real stopped message, its draft with slots filled live from the customer's record, the facts used and the checks, read only.

## Spec
- `docs/03-api-contract.md` line 55 (detail shape); `docs/01-product-spec.md` S4; `docs/04-data-model.md` S4 row (customer context is a live lookup).
- ADR-0026 (draft = wording with tokens, filled live, G6b re-run), ADR-0028..0032 and `docs/decisions-log.md`.
- Existing code to reuse: `src/zyrox/compose/view.py` (`read_stored`, `build_view`, `DraftView`), `apps/api/message_routes.py::get_message_draft` (same opener/cache deps, session closed before the customer call), `src/zyrox/inbox/service.py::detail` (body text from the object store), `src/zyrox/review/service.py`.
- Dashboard: `apps/dashboard/src/app/(app)/approvals/page.tsx` already calls `GET /api/v1/review-items/{id}` via `useQuery(["review", id])`; mocks in `apps/dashboard/src/mocks/handlers.ts` (line ~489) and `seed.ts` (`ReviewSeed`).

## Design check
No new table, service, store, dependency or default. Everything is in `review_items`, `draft_replies` (facts hold references and labels, never values), `inbound_messages`, `classifications`. No migration. No ADR needed. The 501 stub for `GET /review-items/{id}` is removed; approve, reject and assign stay 501.

## Interfaces
Route (in `apps/api/review_routes.py`), `operation_id="get_review_items_id"`, any signed-in role, same deps as `get_message_draft` (`engine`, `who`, `store`, `opener`, `cache`):
`GET /api/v1/review-items/{id}` returns `ReviewItemDetail`. Bad UUID, unknown id, another tenant's id, or message not `ready`: 404 `not_found` ("No such item."). Any review status is readable (not only pending).

Service (`src/zyrox/review/service.py`, export in `__init__`):
```python
@dataclass(frozen=True)
class ReviewHead:  # ReviewRow fields + below
    row: ReviewRow
    message_id: UUID
    trace_id: str
    status: str
def get_head(session: Session, review_id: UUID) -> ReviewHead | None
```
Same `_COLUMNS` / `_FROM` as the list (so `customer_name` = from_name, else from_addr, same as the list), `where r.id = :id`.

Route flow: (1) in `tenant_session`: `head = get_head`; `inbox.detail(session, store, head.message_id)` for `from_addr` and `body_text`; `draft_view.read_stored(session, head.message_id)`. (2) session closed. (3) `draft_view.build_view(stored, message_id, opener=, cache=, tenant_id=)`. Customer system down, record changed, wording no longer approved, or G6b fails now gives the existing "unavailable" view (no body, no values).

Schema changes in `apps/api/schemas.py` (then `make openapi`):
```python
class Draft(BaseModel):
    body: str | None  # null when unavailable or no draft
    state: Literal["draft", "person", "none"]
    unavailable: bool


class Fact(BaseModel):
    label: str
    value: str | None
    source: str


class ReviewItemDetail(ReviewItem):
    confidence: float | None  # from classifications; null if none
    trace_id: str
    message: ReviewMessage  # from_email (raw address, UI masks), body_text
    draft: Draft
    facts: list[Fact]
    documents: list[QuotedDocument]
    checks: list[GuardrailCheck]
```
Mapping: `draft.body/unavailable/state` from `DraftView`; `facts` from `view.facts` (values null when unavailable); `checks` from `view.checks` (stored gates plus "grounding (checked again now)"; empty when unavailable); `documents` from `draft_replies.documents`, keeping only entries whose `doc`, `version`, `section` are strings (ids and labels only; empty today until M4.6); `confidence` from `view.confidence`; `channel="email"`; `version`/`age_s`/reasons from the head row. For `person` / `none` state: `body=None`, `facts=[]`, `checks=[]`.

`read_stored` gets one change: also select `d.documents` into a new `Stored.documents: list[dict] = field(default_factory=list)` (default so existing callers and tests do not break). Add `documents` to nothing else in `DraftView`; the route reads it from `stored`.

Dashboard (`approvals/page.tsx`, small): `draft.unavailable` shows "The draft cannot be shown right now (the customer system could not be reached or the record changed). Open the message in the Inbox or try again." and `draft.state != "draft"` shows "No draft was written. Reply yourself."; Approve and Edit are disabled in those cases with that text; facts list skips null values; `confidence` null shows "AI confidence not measured". Mocks: `handlers.ts` and `seed.ts` types follow the new schema, plus one seeded item with `unavailable: true`.

## Acceptance tests
Unit (`tests/unit/test_review_detail_contract.py`):
1. `ReviewItemDetail` accepts `draft.body=None`, `Fact.value=None`, `confidence=None`; OpenAPI has `GET /review-items/{id}` and no 501 stub.
2. Documents mapping drops entries missing string `doc`/`version`/`section`.
Integration (`tests/integration/test_review_items_detail_api.py`, fake opener, no real customer system):
3. Pending item with draft returns message body, draft body with slots filled from the fake record, facts with values and a source label, stored checks plus the re-run G6b "checked again now".
4. Customer values are not stored: after the call no row in any table, and the stored `draft_replies.body_template`/`facts`, contain the filled amount or name.
5. Opener raises (customer system down): 200, `draft.unavailable=true`, `body=null`, every fact value null, checks empty, no value anywhere in the JSON.
6. Record changed so a reference cannot be filled, or G6b fails on the filled text: same unavailable result.
7. Person-mode item (no draft row): `state="person"`, `body=null`, reason text present, facts empty.
8. `customer_name`, `subject`, `reason_*`, `age_s`, `version` equal what the list returns for the same item.
9. Approved/rejected item is still readable; read writes nothing (no `audit_events`, no `jobs`, no `effect_outbox` rows, `review_items.version` unchanged).
10. Bad UUID and unknown id give 404 `not_found`; unauthenticated gives 401; every signed-in role (agent, reviewer, supervisor, admin) gets 200.
11. `caplog`: no subject, body, address, name, or filled value in any log record; only ids and error types (`draft_view_unavailable id=... error=...`).
12. Approve, reject, assign still return 501.
Isolation (`tests/isolation/test_review_items_detail_isolation.py`, extend the pattern of the list isolation test; no new table):
13. Tenant B asking for tenant A's review item id gets 404 and no customer lookup is made (the fake opener is never called).
14. Tenant A's link/source is never used for tenant B's item (cache key includes tenant id; assert with two tenants and same ref).
Playwright (mock mode, `apps/dashboard/e2e/approvals.spec.ts`):
15. Existing approvals flow still passes; an item with `unavailable: true` shows the unavailable text and Approve is disabled; keyboard A does nothing for it.
16. 390px width: the unavailable message does not overflow.
Also: `make openapi` regenerated; `schema.ts` committed; tsc and eslint clean.

## Steps
1. `review/service.py`: `ReviewHead`, `get_head`; export (~35 lines).
2. `compose/view.py`: `Stored.documents` and the `d.documents` select (~8 lines).
3. `schemas.py`: `Draft`, `Fact`, `ReviewItemDetail` changes (~15 lines).
4. `review_routes.py`: the route and mapping helper; remove the stub line in `stubs.py` (~70 lines).
5. `make openapi`; dashboard page, mocks, seed (~70 lines).
6. Tests 1 to 16 (not counted in the source limit).
Source total about 200 to 250 lines; one PR.

## Risks and open questions (defaults to log in `docs/decisions-log.md`)
- Who may read the detail? Default: any signed-in role of the tenant, same as the Inbox draft and detail (ADR-0026 POC). Revisit before the first client.
- Raw `from_email` is returned in `message` (the contract needs it); the UI masks it like the list. Default: keep, no logging of it.
- Which statuses are readable? Default: all, because a link to a handled item must not 404.
- Unavailable or person-mode items: Default is that Approve and Edit are disabled in the UI (approve is 501 until PR 24 anyway; PR 24 must also refuse server-side).
- `confidence` null when the message has no classification row: default is "not measured", never a made-up 0.
- `documents` shape in `draft_replies.documents` is not yet written by any code (M4.6a, M4.6b). Default: pass only well-formed string entries; empty list otherwise.
- Customer-call latency: the 5-minute cache is reused; a slow opener is not given a new timeout here (the 28a hardening list covers deferral caps). No STOP items (no pricing, privacy rule change or client promise).
