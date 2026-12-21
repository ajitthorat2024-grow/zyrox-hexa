# 03 API contract: dashboard and chat

The dashboard talks only to this API (FastAPI, `apps/api/`). The OpenAPI schema generated from the code is the final truth; this file is the agreed starting shape. Webhook and ingest endpoints for connectors are in `reference/email-connector-architecture/`.

## Conventions

- Base path `/api/v1`. JSON, `snake_case` fields. Times ISO-8601 UTC. Money `{ "amount": "2499.00", "currency": "INR" }` (string decimal).
- Auth: session cookie (httpOnly, Secure, SameSite=Lax) + CSRF header `X-CSRF-Token` on mutations. Tenant comes from the session, never from the URL or body.
- Lists: `?limit=50&cursor=…` → `{ "items": [...], "next_cursor": "…" | null }`.
- Errors: RFC 9457 problem JSON `{ "type", "title", "status", "detail", "code" }`. Codes used by the UI: `already_handled`, `grounding_failed`, `needs_second_approval`, `forbidden_role`, `connector_test_failed`.
- Every mutation writes an `audit_events` row and returns `trace_id` in the `X-Trace-Id` header.
- Roles in brackets: [A] admin, [S] supervisor, [G] agent, [R] reviewer. No bracket = any signed-in user.

## Auth (S1)

| Method | Path | Body / query | Returns |
| --- | --- | --- | --- |
| POST | `/auth/login` | `{email, password, remember}` | `{mfa_required, enrollment_required}`; a session when both are false |
| GET | `/auth/providers` | | `{google: bool}`: which sign-in methods are on |
| GET | `/auth/google/start` | | 302 to Google; `404 google_disabled` while switched off |
| GET | `/auth/google/callback` | `code, state` | 302 to `/`, `/login?step=code`, `/login?step=enroll`, or `/login?error=google_state\|google_failed\|google_unverified\|google_no_account\|google_mismatch` |
| POST | `/auth/mfa/verify` | `{code}` | session; `409 enrollment_required` if nothing is enrolled |
| POST | `/auth/mfa/enroll/start` | | `{secret, uri, qr_data_uri}`; replaces any earlier unconfirmed secret; `409 already_enrolled` |
| POST | `/auth/mfa/enroll/confirm` | `{code}` | session. Admins must do this before their first session |
| POST | `/auth/logout` | | 204 |
| POST | `/auth/password/forgot` | `{email}` | 202 |
| GET | `/me` | | `{user:{id,name,email,role}, tenant:{id,name}, permissions:[...]}` |

## Overview (S2)

| Method | Path | Returns |
| --- | --- | --- |
| GET | `/stats/overview?range=today|7d|30d` | `{emails_received, emails_delta_pct, chats_answered, chat_first_words_ms_avg, ai_answered_pct, waiting_for_approval}` |
| GET | `/stats/hourly?date=YYYY-MM-DD` | `{hours:[{hour, messages}]}` (IST hours) |
| GET | `/stats/outcomes?range=` | `{ai_answered, sent_to_person, blocked}` |
| GET | `/aiops/health` | `{gold_accuracy_pct, avg_email_reply_s, guardrail_blocks_today, model_version, drift:"normal|warning|alert", gpu_cost_today, gpu_budget_today}`; admin only; every field nullable, null = not measured (only `gold_accuracy_pct` and `model_version` have a source today) |

## Inbox (S3)

| Method | Path | Notes |
| --- | --- | --- |
| GET | `/messages?topic=&status=&q=&cursor=` | items: `{id, from_name, from_email, subject, received_at, topic, status:"auto_replied|waiting_approval|with_person", has_attachments, ai_state:"done|waiting_for_ai"}` (`waiting_for_ai`: not yet classified because the AI could not be reached; the job retries hourly, ADR-0020) |
| GET | `/messages/topic-counts?range=` | `{All: n, Refund: n, …}` |
| GET | `/messages/{id}` | `{…list fields (incl. ai_state), body_text, attachments:[{id,name,mime,scan:"clean|infected|pending"}], classification:{topic,intent,entities:[{type,value}],confidence,method}, customer:{id,display,match_method,summary,owner_verified,refund:{refund_id,amount,currency,status,expected_by}\|null}\|null, reply:{state:"sent|draft|none", body, sent_at}, trace_id}` |
| GET | `/messages/{id}/draft` | `{state:"draft|person|none", draft_only:true, review_status, mode, reason_code, reason_text, confidence, intent, topic, policy_version, template_id, template_version, unavailable, body, facts:[{label,value\|null,source}], checks:[{gate,name,passed}], trace_id}`. Read only. 404 `not_found` for an unknown message. |
| GET | `/attachments/{id}/url` | short-lived signed URL; 403 if not clean |
| POST | `/messages/{id}/corrections` [R,G,A] | `{field:"topic|intent", new_value, reason}` |
| POST | `/messages/{id}/escalate` [G,A] | `{reason}` (1 to 500 chars, masked) → 204; creates one review item (`sent_by_person`) and audits it; if an item already exists, 204 and nothing changes; admin and agent only |

## Needs approval (S4)

| Method | Path | Notes |
| --- | --- | --- |
| GET | `/review-items?status=pending&cursor=` | `{id, customer_name, channel, subject, reason_code, reason_text, age_s, version}` |
| GET | `/review-items/{id}` | Any signed-in role; any review status; read only. `{…list fields, confidence (null if not measured), trace_id, message:{from_email, body_text}, draft:{body, state:"draft"\|"person"\|"none", unavailable}, facts:[{label,value,source}], documents:[{doc,version,section}], checks:[{gate,name,passed}]}`. Slots are filled live from the customer's record and G6b runs again ("grounding (checked again now)"). If the customer system cannot be reached, the record changed or G6b fails now: 200 with `draft.unavailable=true`, `body` null, every fact `value` null and `checks` empty. A person item has `state="person"`, `body` null and no facts. 404 `not_found` for a bad id, another tenant's item or a message that is not ready. |
| POST | `/review-items/{id}/approve` [G,A] | `{body?, version}` → 200, or 409 `already_handled`, or 422 `grounding_failed` with `{unmatched:[…]}` |
| POST | `/review-items/{id}/reject` [G,A] | `{reason, version}` |
| POST | `/review-items/{id}/assign` [G,S,A] | `{team_id | user_id, version}` |
| GET | `/review-items/count` | `{pending}` (also pushed on agent WebSocket) |

## Spam (S5)

| Method | Path | Notes |
| --- | --- | --- |
| GET | `/spam?reason=&cursor=` | `{id, from_email, subject, reason:"spam|phishing|virus|auto_reply|bounce|newsletter", score, received_at}` |
| GET | `/spam/stats` | `{stopped_today, released_7d, viruses_today}` |
| POST | `/spam/{id}/release` [G,A] | 409 if `virus` |
| POST | `/spam/{id}/block-sender` [A] | `{scope:"address|domain"}` |

## Chats (S6)

| Method | Path | Notes |
| --- | --- | --- |
| GET | `/conversations?status=&cursor=` | `{id, customer_name, last_text, last_at, status:"ai|waiting_person|agent|resolved"}` |
| GET | `/conversations/{id}` | `{…, messages:[{id, role:"customer|ai|agent", author, text, sources:[…], at}], customer:{…}, assigned_agent}` |
| POST | `/conversations/{id}/takeover` [G,A] | 409 `already_handled` if another agent has it |
| POST | `/conversations/{id}/messages` [G,A] | `{text}` (only after takeover) |
| POST | `/conversations/{id}/release` [G,A] | hand back to AI |
| POST | `/conversations/{id}/resolve` [G,A] | |
| WS | `/ws/agent` | server events: `review.count`, `chat.created`, `chat.message`, `chat.status`, `chat.handoff_requested`, `connector.status` |
| WS | `/ws/chat?widget_key=` | customer widget: `hello`, `auth.email_code`, `message`, `typing`, server `delta` (streamed tokens), `done`, `agent_joined` |

## Own chatbot API (S9 "Your own chatbot")

| Method | Path | Notes |
| --- | --- | --- |
| POST | `/public/chat/messages` | header `Authorization: Bearer <tenant api key>`; `{conversation_ref, customer:{email?,phone?}, text}` → `{reply, sources, handoff:bool}`; optional SSE with `Accept: text/event-stream` |

## Audit (S7)

| Method | Path | Notes |
| --- | --- | --- |
| GET | `/audit-events?channel=&result=&from=&to=&q=&cursor=` [S,A] | `{id, at, channel, customer, topic, result, trace_id}` |
| GET | `/traces/{trace_id}` [S,A,G] | `{trace_id, total_ms, steps:[{name, detail, offset_ms, status, gate?}], model_version, policy_version, manifest_id, kms_key_alias}` Read-only, built from this tenant's audit events (max 200 steps, oldest first). Unknown id and another tenant's id both give 404 `not_found`. Needs `traces:read`. Ids and codes only; `customer` is the customer id, never a name. |
| GET | `/audit-events/export.csv?…` [S,A] | streamed CSV, audited |

## Knowledge (S8)

| Method | Path | Notes |
| --- | --- | --- |
| GET | `/kb/documents` | `{id, name, kind, version, owner, used_30d, status:"indexing|waiting_approval|approved|retired|failed"}` |
| POST | `/kb/documents` [A,S] | multipart `file` or `{url}`; starts indexing job |
| POST | `/kb/documents/{id}/approve` [A] | retires previous version of same doc |
| POST | `/kb/documents/{id}/retire` [A] | |
| POST | `/kb/test-query` | `{question}` → `{answer | null, sources:[{doc,version,section,score}]}` |

## Connectors (S9)

| Method | Path | Notes |
| --- | --- | --- |
| GET | `/connectors/catalog` | static list with `type, group, status:"available|soon"` |
| GET | `/channel-accounts` | connected mailboxes/chat sites `{id,type,display,status,detail,last_sync_at}` |
| GET | `/connectors/google/start` [A] | OAuth start |
| POST | `/channel-accounts` [A] | `{type:"imap_smtp|ses|chat_widget|own_bot", config}`; secrets go to Secrets Manager, only `secret_ref` stored |
| POST | `/channel-accounts/{id}/test` [A] | |
| DELETE | `/channel-accounts/{id}` [A] | |
| POST | `/channel-accounts/{id}/api-key` [A] | returns the key once |
| GET | `/customer-sources` | `{id,type,display,status:"connected|failing|pending",detail,customer_count,last_sync_at}`; never a secret or the column mapping; does not open the customer system |
| POST | `/customer-sources` [A] | `{type:"postgres|mysql|sqlserver|rest|csv", config, mapping:{email,phone,order_id,…}}` |
| POST | `/customer-sources/{id}/test` [A] | `{ok, checks:[{name:"connect|read_only|sample_lookup",passed}], customer_count, status:"active|failed"}`; a pass turns the source on and records the read-only proof; a failed check is still HTTP 200 with `ok:false` and the source is never `active` |
| PUT | `/customer-sources/{id}/mapping` [A] | |
| POST | `/alerts/slack` [A] | webhook URL → secret |

## Settings (S10)

| Method | Path | Notes |
| --- | --- | --- |
| GET [any] / PUT [A] | `/settings/kill-switch` | `{paused:bool}`; effective within 5 s; a PUT with the value already stored changes and audits nothing |
| GET | `/policies/current` | per-topic `{topic, mode:"auto_send|draft|person", min_confidence, max_amount?}` + version |
| POST | `/policies/proposals` [A] | new version; returns `needs_second_approval` when risky |
| POST | `/policies/proposals/{id}/approve` [A, not the proposer] | |
| GET | `/users` [A,S] / POST `/users/invite` [A] / PATCH `/users/{id}` [A] / DELETE `/users/{id}` [A] | Invite body `{name, email, role}`; 201 `{user, invite_link, expires_at}` (`Cache-Control: no-store`; link shown once, valid 7 days, single use, no email sent; ADR-0033). PATCH body `{role}` returns the user (same role: no change, no audit). DELETE is soft (204): access and sessions end at once. 409 `email_taken` (same answer for any address already in use), 409 `last_admin`, 409 `cannot_change_self`, 404 `not_found`, 422 bad name, email or role. Each change writes one audit row (role only). |
| GET [any] / PUT [A] | `/settings/data` | PUT `{retention_days 7..90, max_auto_replies_per_hour 0..2000}` (whole numbers, else 422); GET adds read-only `{region, kms_key_alias}` (a PUT cannot change them); a change is audited with old and new values |

## Added while building the dashboard (M2)

The screens needed these. The shapes are in `apps/api/schemas.py` and `openapi.json`.

| Method | Path | Used by |
| --- | --- | --- |
| GET | `/conversations/stats` | S6 "live now" and "asking for a person" counts |
| PUT | `/settings/data` body `{retention_days, max_auto_replies_per_hour}` | S10 |
| POST | `/kb/documents/link` | S8 adding a web page (file upload stays `POST /kb/documents`) |
| POST | `/customer-sources/test` | S9 testing a database before saving it |
| DELETE | `/customer-sources/{id}` | S9 disconnect |

Also: `GET /traces/{id}` returns `customer`, `topic` and `started_at`; `GET /policies/current`
returns the `pending` proposal; audit events return `result_text` as a fixed phrase, never a name ("Auto-replied", "Approved by a person", "Blocked"). Review item
detail returns `confidence` and `trace_id`, and spam items return `trace_id`, so every AI decision can
link to its trace.

`GET /policies/current` (any signed-in role): no row means the default file as v1, nothing written; `pending` is null until proposals.

## AI Health (admins only, `ai:read`)

Numbers and names only. No email text is ever returned. The shapes are in `apps/api/schemas.py`.

| Method | Path | Notes |
| --- | --- | --- |
| GET | `/ai-ops` | `get_ai_ops`. Headline numbers for the last 24 hours (`classified_24h`, `auto_share`, `latency_p95_ms`, `error_rate`), the last accuracy check (`eval_accuracy`, `eval_labelled`), how many personal items were hidden from the AI (`pii_redacted_24h`, and `pii_by_class_24h`: class name to count, e.g. `{"phone": 20, "name": 7}`; counts only, always present, 0 and `{}` when nothing was hidden) and the 25 most recent model calls (`recent_calls`) |
| GET | `/ai-health/evals?limit=20` | `list_eval_runs`. Saved accuracy checks, newest first. `limit` is 1 to 100, default 20. Returns `{runs:[{id, at, model?, prompt_version?, labelled, correct, accuracy, human:{correct,total}, synthetic:{…}, held_out:{…}, flagged_for_person, avg_seconds?, by_method:[{method,correct,total}], per_topic:[{topic,correct,total}], top_mistakes:[{label,predicted,count}], backfilled}]}`. `human` is your corrections, `synthetic` the practice emails, `held_out` the unseen practice emails. `backfilled` is true for rows added from earlier results. Older rows with no counts return zero totals and empty lists |

## Customer panel on a message (M4.5, ADR-0023)

`GET /messages/{id}/draft` fills the draft's `{{slot}}` tokens live from the customer record (same 5-minute cache, nothing stored) and runs the grounding check (G6b) again; the G6b entry in `checks` is named "grounding (checked again now)". `unavailable:true` (customer system down, record or wording changed, or the check fails now) returns no `body` and every fact `value` null, still 200. `state:"none"` means no draft was written. `draft_only` is always true: the endpoint never sends or writes. Any signed-in role may read it (POC, same as the mail body). It is separate from `reply` on `GET /messages/{id}`, which is unchanged.

`customer` on `GET /messages/{id}` is fetched live from the client's customer system on each view (kept in memory for 5 minutes, never stored or logged). It is `null` when the mail has no customer link yet. Any signed-in role of the tenant sees the matched fields, the same as the mail body (confirmed by Ajit for the POC; revisit before the first real client). `display` says:

- the customer's name, with `owner_verified:true`, `summary` and `refund`, when the sender's email matched exactly one record;
- `Possible match, not verified` when only an order id or a phone number matched: `summary` is empty, `refund` is null and the customer system is not asked;
- `No match` when nothing matched (`id` is null);
- `Customer system unavailable` when the system cannot be reached (HTTP 200, `refund` null, the rest of the detail intact, never old data).
