# 01 Product spec: MailDesk AI Email + AI ChatBot (v1)

What each screen must do, who uses it, and how we know it works. The clickable designs are in `design/screens/` (and on the design canvas). Backend behaviour is described in `reference/Developer_Guide_v1.0.md`; this file is the user-facing view.

## 1. Users and roles

| Role | Who | Can do |
| --- | --- | --- |
| Admin | Client's support head | Everything: connectors, rules, kill switch, team, knowledge approval |
| Supervisor | Team lead | Read everything, reports, audit, reassign |
| Agent | Support staff | Approve/edit/reject drafts, take over chats, reply |
| Reviewer | Support staff | Correct AI topics (corrections become training data) |
| ML lead | Our ops staff | AI Ops views, releases, rollback (not a client role) |

Permissions are checked in the API, not only hidden in the UI.

## 2. v1 scope

In: email via Google Workspace, own mail server (IMAP/SMTP) and Amazon SES; MailDesk AI website chat widget; client's own chatbot via REST API; read-only customer database (PostgreSQL, MySQL, SQL Server, REST API, CSV upload); the 10 screens below; English replies.
Later (phase 2): WhatsApp, Microsoft 365, Hindi/Marathi replies, LLM rewrite of templates beyond pilot tenants, ticket queues screen with SLA board, billing.

## 3. Screens

Each screen lists its features (F), important rules (R), and acceptance criteria (AC). Screen numbers match the design canvas.

### S1 Sign in
- F: Continue with Google Workspace (OIDC); work email + password; two-step code (TOTP) after sign in; "keep me signed in" (30-day refresh token on that device); forgot password by email link.
- R: lock account for 15 min after 5 failed tries; every sign-in writes an audit event; sessions are httpOnly secure cookies.
- AC: a user with MFA cannot reach any screen without the code; wrong tenant domain is refused with a clear message.

### S2 Overview
- F: range switch (Today, 7 days, 30 days); tiles: emails received, chats answered, % answered by AI, waiting for you (links to S4); messages per hour chart with hover values; "what happened" breakdown (answered by AI / sent to a person / spam and auto-mail blocked); "needs you now" top 3 (links to S4); AI health card (reply accuracy on gold set, average reply time, guardrail blocks, model in use, drift status, GPU cost vs budget).
- R: numbers come from `GET /stats/*`, cached 60 s; times in IST.
- AC: tiles match the audit log counts for the same range; empty state for a new tenant says "Connect a mailbox to get started" with a link to S9.

### S3 Inbox
- F: list of emails with sender, subject, AI topic chip, status chip (Auto-replied, Waiting for approval, Sent to a person), attachment chip, time; filter chips by AI topic with counts; search; detail panel with the email text, "what the AI understood" (topic, intent, entities found, confidence, matched customer), the reply sent or the draft, "See full trace" (S7) and "Send to a person".
- F: reviewer can correct the topic from the detail panel (dropdown + required reason).
- R: the body is shown only to roles allowed to read it; attachments open via short-lived signed URLs after the virus scan passed.
- AC: changing the topic writes a `corrections` row and an audit event; the list updates in place; infinite scroll with cursor pagination.

### S4 Needs approval (approval queue)
- F: queue sorted by oldest first, with reason chip (e.g. Refund above ₹4,999, Legal words, Low confidence 0.61, New sender, Missing parcel) and age; detail with customer message, AI draft, facts used from customer records, approved documents quoted, guardrail checks passed; buttons Approve and send, Edit draft (inline editor), Assign to team, Reject draft (reason required); count in the side menu.
- R: approve re-runs the grounding check on the edited text; if it fails the user sees which facts don't match. Sending goes through the outbox. Two people cannot act on the same item (optimistic lock: second user sees "already handled by X").
- AC: keyboard shortcuts A/E/R/J/K work; target under 30 s per item; every action writes an audit event and, for edits, a correction.

### S5 Spam and auto-mail
- F: tiles (stopped today, real mail released this week, viruses caught); filter chips by reason (Spam, Phishing link, Virus in file, Auto-reply, Bounce, Newsletter); table with sender, subject, reason, score; actions Not spam, release / Block sender.
- R: release sends the message back into the pipeline as new; blocked senders go to the tenant block list; virus mail can never be released (button hidden); spam kept 30 days then deleted.
- AC: released item appears in S3 within a minute; release counts as a spam-filter correction.

### S6 Chats
- F: session list with status (AI answering, Asking for a person, Resolved, With agent); live transcript with sources shown under AI answers; Take over chat; agent reply box; hand back to AI; customer record card (read-only) and link to the trace.
- R: AI first words under 1.5 s (P95); customer asks for a person or AI confidence low → status "Asking for a person" and agents get a notification; after takeover the AI stops answering in that chat.
- AC: two agents cannot take the same chat; transcript updates live over WebSocket; widget shows "Neha has joined" when an agent takes over.

### S7 Audit and traces
- F: filters (channel, result, date range, search by customer or trace ID); log table (time, channel, customer, topic, result); trace panel with each step, timing, detail, model version, policy version, encryption key alias; Export CSV.
- R: audit is append-only; export is limited to Admin/Supervisor and is itself audited; personal data in export follows role permissions.
- AC: every message in S3/S6 has a trace reachable in one click; trace steps match the pipeline layers.

### S8 Knowledge documents
- F: upload (PDF, Word, Excel, web page link; scanned files via OCR); table with name, version, times used in replies (30 days), status (Waiting for approval, Approved, Retired); Approve; retire old version automatically when a new version is approved; "Test the AI" box that shows the answer and the exact source section and match score.
- R: AI uses only Approved documents; approving needs Admin; new document goes through the indexing pipeline (pipeline 10) before it can be approved.
- AC: a test question answered from a Retired document is impossible; answer shows "No approved answer found" when match is below threshold.

### S9 Connectors
- F: groups: Email (Google Workspace, own mail server, Amazon SES), Chat (MailDesk AI chat widget with embed code, your own chatbot via API key + webhook), Customer data (PostgreSQL, MySQL, SQL Server, REST API, CSV/Excel upload), Team alerts (Slack, email alerts); each card shows status, details when connected (mailboxes, customer count, last sync), Connect / Manage.
- F: connect flows: Google OAuth consent; IMAP/SMTP form with "test connection"; database form (host, port, db, read-only user, password stored in secrets manager) + field mapping (customer email, phone, order ID → our identity resolver) + test query; API key generation for own chatbot.
- R: database connection must prove it is read-only (we try a harmless write in a transaction and expect it to fail); new customers are picked up on every lookup (live query) or by sync for CSV.
- AC: a failing connector shows a red status and an alert; disconnect asks for confirmation and stops sync within a minute.

### S10 Settings
- F: Pause all auto-replies (kill switch); auto-reply rules per topic: Auto-send / Draft for approval / Always a person, with minimum confidence and amount limits; team and roles (invite, change role, remove); security and data (encryption status, region, PII masking, retention period, max auto-replies per hour).
- R: turning auto-send on or lowering a threshold creates a new policy version that a second admin must approve; kill switch takes effect within 5 seconds for all workers; all changes audited.
- AC: with the kill switch on, nothing is sent; every would-be send appears in S4.

## 4. Non-functional targets (from the HLD)

Email routed under 60 s; chat first words P95 1.5 s, full answer 4 s; 99.5% monthly availability for the dashboard; RPO 5 min; every page loads under 2 s on a normal laptop; data in AWS Mumbai.

## 5. Open questions for Ajit

1. Exact refund limit and other money thresholds per tenant default **Answer (2026-12-01):** default refund limit ₹4,999 (the screen designs still show ₹10,000). Open: do other money thresholds use the same value?
2. Do clients see AI Ops (GPU cost) or only our team? **Answer (2026-12-01):** clients see it. Open: which client roles?
3. Product name on the screens: ZYROX alone, or "ZYROX Support"? **Answer (2026-12-04):** "Zyrox Hexa". Code, package and repository names do not change.
   Product name, newer answer **Answer (2026-12-14):** "MailDesk AI" (ADR-0027). The 2026-12-04 answer above stays as history.
4. Is Hindi needed in v1 replies? **Answer (2026-12-01):** no.

## 6. Decisions after the questions

- **Raw mail is kept 90 days** (2026-12-04), not the 365-day default. Audit events keep their own, longer retention. The `retention_days` default in `tenant_settings` is now 90 (migration 0003).
- **Admins must set up an authenticator app** (2026-12-04) before they get a session. Other roles may sign in with a password alone until a later decision.
- **Spam is kept 30 days** (2026-12-04), shorter than other raw mail (90 days), as in Developer Guide 9.5. Released spam becomes ordinary mail and follows the 90-day rule.
- **Google sign-in is built but switched off** until a Google client ID and secret are set.
