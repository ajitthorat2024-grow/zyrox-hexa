# ADR-0007: Spam and automated-mail filter (M3, layer 3a)

Status: accepted. Date: 2026-12-04.

## Decision

A `spam_check` job runs after preprocessing. Filters run cheapest first and the first one that
decides ends the run:

1. **F4 tenant block list** (`sender_blocklist`, address or `@domain`): SPAM, score 100.
2. **F3 header rules** (signals from ADR-0006): delivery report, `Auto-Submitted`, `X-Autoreply`,
   null `Return-Path` from a no-reply sender (bounce); `List-Unsubscribe`, `List-Id`,
   `Precedence: bulk/list/junk` (newsletter); a no-reply sender that is not answering anything
   (auto reply). Result AUTOMATED.
3. **F1 sender authentication** (SPF/DKIM/DMARC from the topmost header): DMARC fail is SUSPECT; all
   three failing is SUSPECT with reason `phishing`. One failure alone never stops mail, because
   forwarding breaks SPF.

SPAM and AUTOMATED: message state `spam`, a `spam_verdicts` row, **no `classify` job**. SUSPECT:
a verdict row is kept, state `ready`, `classify` is queued (a person sees it in review). CLEAN: no
verdict row, state `ready`, `classify` queued.

Not in M3: F2 Rspamd (needs our own mail server), F5 ML score (needs about 1,000 labelled
examples), provider verdicts such as the Gmail SPAM label or SES verdicts (no connector supplies
them yet), and a tenant allowlist (no table for it in ADR-0004; added with the settings screen).
Virus verdicts arrive with attachment scanning in M4; the API already refuses to release them (409).

## Actions

- **Release** (`spam:release`: admin, agent): sets `released_by/at`, state `ready`, queues one
  `classify` job. The update only matches an unreleased verdict, so a second click queues nothing.
- **Block sender** (`spam:block`: admin): writes `sender_blocklist` for the address or `@domain`;
  the next mail from it is SPAM through F4.
- **List and stats** (`spam:read`: admin, agent, supervisor, reviewer). The list shows SPAM and
  AUTOMATED that have not been released.
- Release and block are written to `audit_events`, with no mail text.

## Consequences

Nothing is deleted here; retention (PR 9) removes spam after 30 days. Rules are plain Python and
easy to read, so a wrong verdict can be explained from the `filters` column.
