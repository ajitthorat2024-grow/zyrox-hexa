# ADR-0021: Spam content rules (F5-lite)

Status: accepted by Ajit 2026-12-13 (including: Gmail spam label not used for now; noted as a possible later weak signal). Date: 2026-12-13. Amends ADR-0007 ("no F5 yet").

## Context
Our spam filter (ADR-0007) has four checks: the tenant block list, header rules for bounces, auto replies and newsletters, and sender authentication (SPF/DKIM/DMARC). It does not look at what the mail says. ADR-0007 also ignores provider verdicts such as the Gmail SPAM label. As a result, 0 of the 80 synthetic spam mails reached Spam: they have clean headers and no block-list entry, so they were classified like normal mail. Real spam from real senders will behave the same way.

## Decision
1. Add a small content-rule filter, "F5-lite", as `content_rules()` in `src/zyrox/spam/filters.py`. It is plain Python and uses no model.
2. The rules are data, not code (CLAUDE.md rule 9): a versioned file `policies/spam_phrases.yml` holds groups of phrases and patterns. It changes by PR and is covered by an eval over the generator data.
3. Input is the subject plus the first 2,000 characters of the cleaned text. Matching is case-insensitive.
4. A mail is stopped as spam only with two independent hits, from two different groups. One hit, or two hits in the same group, never stops a mail.
5. The filter runs after F4 and F3, and after F1, before the mail is treated as clean. The result is SPAM, with the rule ids as the reason.
6. Nothing stopped is hidden for good. It appears in Spam and a person can release it with the existing release flow (ADR-0007). A release does not change the rules or teach the filter anything silently; changing the rules is a PR to the policy file.
7. No message text is logged or stored. Only the rule ids that fired are recorded on the spam verdict (in the `filters` column), with a count per rule id. No subject, body or sender is written.
8. The provider (Gmail) spam label is not used now. It may be added later as a weak signal, in a separate ADR and PR.
9. A `respam` helper (local operator script, tenant-scoped, `ENVIRONMENT=local` only) re-runs the spam check on existing mails that have no human decision and no spam verdict, so mail already in the system can move to Spam.
10. No migration and no new table.

## Consequences
- Amends ADR-0007: F5 now exists as a rule filter, not as a trained model. The trained F5 score (about 1,000 labelled examples) stays a later option.
- Risk: a false positive hides real customer mail. Mitigations: the two-hit, two-group rule; stopped mail stays visible and releasable in Spam; the phrase file is easy to tune; an eval over the generator data checks both missed spam and wrongly stopped normal mail before any change is merged.
- Spam is still kept 30 days before retention removes it (ADR-0007).
- Classification rows that already exist for mail moved to Spam by `respam` stay, but the mail is no longer listed as ready.
- No personal data is added to logs, traces or fixtures.
