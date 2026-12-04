# ADR-0006: How preprocessing reads mail, and two tools we do not use
Status: accepted
Date: 2026-12-04

Context: Developer Guide 9.4 says preprocessing turns a raw email into clean text, a language, a
thread key and the authentication results, using the Python `email` package, `html2text`, `talon`
and `lingua`. Two of those do not fit.

## Decision

**Not `talon`.** It installs, but it pulls in numpy, scipy and scikit-learn (about 200 MB) for a
signature classifier we would not train, it is unmaintained, and every dependency is something
`pip-audit` has to keep clean. Quote stripping is rules over text, which we can read and test.

**Not `html2text`.** It is GPL-3.0, and we need control over quoted HTML: Gmail wraps the old
thread in `<div class="gmail_quote">`, and that must come out as quoted text so the same quote rules
apply to plain and HTML mail. A small converter on the standard library parser does both.

**Used as the guide says:** the `email` package with `policy.default`, and `lingua` (Apache-2.0)
restricted to English, Hindi, Marathi, Bengali, Gujarati, Punjabi, Tamil, Telugu and Urdu. Hindi
written in Latin letters ("Hinglish") is read as English; that is a known limit, not a bug.

**What the quote rules do.** They split the text into the new message, the quoted older mail and
the signature, and the AI reads only the new message. They are cautious by design, because
dropping a customer's words is worse than keeping a little old thread:

- A reply quote is cut at an "On ... wrote:" line (also French, German, Spanish, Hindi and Marathi
  forms, and when the line wraps), at `-----Original Message-----`, or at an Outlook
  `From / Sent / To / Subject` block. A cut at "wrote:" happens only if everything after it is
  quoted with `>`; if the customer answered between the quotes (inline reply), nothing is cut.
- **Forwards are not cut.** When the subject starts with Fwd/Fw or the text has a forwarded-message
  marker, the forwarded mail is the customer's substance, so it stays.
- A signature is cut only at the standard `-- ` delimiter (near the end) or a mobile footer such as
  "Sent from my iPhone". Names and phone numbers are never guessed at.
- If cutting would leave nothing, the whole text is used instead.

**Where the result goes.** A JSON document in S3 at `text/{tenant}/{yyyy}/{mm}/{message_id}.json`
(`reply`, `quoted`, `signature`, `is_forward`, `body_source`, `signals`). Its key is `text_ref` on the
message. No email text goes into Postgres, logs or the queue. `signals` holds the header facts the
spam filter needs (Auto-Submitted, Precedence, List-Unsubscribe, null Return-Path, no-reply sender,
delivery report), so PR 5 does not parse raw mail again.

**Authentication results.** Only the first (topmost) `Authentication-Results` header is read: the
receiving provider adds its own on top, and a sender can forge lower ones. Values are limited to a
fixed set; the header itself is never stored.

**Thread key.** `mid:` plus a hash of the first Message-ID in `References`, else `In-Reply-To`, else
the message's own. A reply therefore shares a key with the mail it answers, across channels. A
provider thread id (Gmail `threadId`) is added with the Gmail connector (PR 8).

**The job.** `preprocess` reads the raw file, writes the JSON, then in one short step updates the
message (`state = preprocessed`, language, thread key, authentication results) and queues
`spam_check`. It does nothing if the message is already past `new`, so running twice is safe. The S3
calls happen while the job's transaction is open but before any row is locked or written; this is
the one place the "no outside calls in a transaction" rule is bent, and only for reads and writes of
content-addressed files.

## Consequences

- `lingua` is a new dependency (Apache-2.0); `talon` and `html2text` are not.
- A `spam_check` job waits in the queue until PR 5 registers its handler: the worker only claims
  kinds that have a handler.
- Real mail will find cases the fixtures do not. Each one becomes a new file in
  `tests/fixtures/emails/` with its expected result.
