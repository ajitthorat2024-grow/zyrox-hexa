# ADR-0018: Fast ML tier for the classifier (tier 2)

Status: accepted (2026-12-11), with the bar raised to 50 labels and 95% accuracy. Follows ADR-0011 (LLM client), ADR-0013 (classifier tiers),
ADR-0014 (corrections), ADR-0015 (eval), ADR-0016 (mailbox types), ADR-0017 (observability).

## Context
Every email that rules cannot settle goes to the local Qwen model: about 8 s per email after PR #38,
and the target is 5,000 emails a day on a laptop. The Developer Guide (9.7) puts a fast model
between rules and the LLM: an embedding plus a small scikit-learn classifier, about 50 ms on CPU.
It only works once a tenant has labelled examples; people's corrections (ADR-0014) are those
examples. Today one tenant (Acme Retail) has 1 label, so the tier must stay off until there is
enough data, and everything must keep working through rules and the LLM.

The bge-m3 embedding client already exists (PR #42, Ollama `/api/embed`, 1024 numbers per text).

## Decision
1. **Embeddings through Ollama `bge-m3`**, not a Python library. No PyTorch on the laptop (about
   2 GB of RAM saved); the same Ollama server is already running. The model is selected by
   `EMBEDDINGS_MODEL`.
2. **`email_embeddings` table**: `message_id` (primary key, cascade on delete with the message),
   `tenant_id` (row-level security like every table), `model`, `embedding vector(1024)` (pgvector,
   already in the compose image), `created_at`. It holds numbers only, never text. It disappears
   with the mail under the 90-day retention (ADR-0010), exactly like `corrections`.
3. **One embedding per cleaned email**, made once in the pipeline after preprocess (the text the
   classifier already sees, with personal numbers masked). Re-classifying reuses it.
4. **Per-tenant, per-mailbox-type model.** scikit-learn `LogisticRegression` trained from that
   tenant's corrections plus its confirmed ("Topic is correct") labels, joined to their embeddings.
   Trained by a job (`scripts.train_fast_tier`, and a worker job after corrections, at most once per
   10 minutes per tenant). Stored in the tenant's own `fast_models` row as **JSON coefficients**
   (topics, weights, intercepts; no pickle anywhere), with tenant, mailbox type, version, trained_on
   count, threshold and cross-validated accuracy.
5. **Cold start.** The tier is off for a tenant and mailbox type until there are at least 50
   labelled examples with at least 2 per topic it would predict, and cross-validated accuracy of at
   least 95% (every label is tested once; a 20% hold-out of 50 items is too noisy). Below that, mail goes to the LLM as today.
6. **Threshold per tenant.** Tier 2 answers only when its top probability is at or above the
   tenant's threshold (starting at 0.90, chosen from the held-out data so the mistakes it would make
   stay under 5%). A wrong guess here is cheaper than at the LLM: it can only set topic and intent,
   and `action_needed` mail never takes this shortcut (it always goes to the LLM and the assistant),
   because wrongly skipping something that needs a person is the costly mistake.
7. **Routing and tracing.** A tier 2 answer is stored with `method = fast_ml`, `runs = 1`,
   confidence = its probability. It is recorded in `llm_calls` with model `fast-ml` and zero tokens
   so the AI Health page and Grafana show how many emails skipped the LLM.
8. **Evaluation.** `scripts.classify_eval` reports tier 2 separately from the LLM, so we can see
   whether the fast tier is as accurate as the model it replaces.

## Options considered
- **A Python embedding library (sentence-transformers).** Works offline, but pulls in PyTorch (about
  2 GB) on a laptop at 85% memory. Lost on memory.
- **Embeddings through Ollama (chosen).** One more HTTP call of about 50 to 100 ms, no new runtime.
- **Skip training, use nearest examples (kNN) with pgvector.** Simple and needs no training job, but
  gives no calibrated probability for a threshold. Kept as a fallback if logistic regression
  disappoints with few examples.
- **Keep everything on the LLM.** Simplest, but 8 s per email does not reach 5,000 a day on one
  laptop.

## Consequences
- Most mail eventually skips the LLM once a tenant has labels; the speed gain depends on labelling.
- New dependency: `scikit-learn` (and numpy with it). The new table and `fast_models` need a
  migration; after it the API, worker and dashboard restart together.
- Embeddings are derived from mail text, so they are personal data: they are tenant-isolated and
  deleted with the mail. They are never logged or exported.
- Accuracy can drift if labels are biased; the eval and the AI Health page are how we notice.

## Decisions by Ajit (2026-12-11)
Also agreed: the answer's `method` is the existing `ml` value; the embedding is made when the classify
step runs; intent and action level of a tier-2 answer come from the topic's most common labelled
value; labels older than the 90-day retention drop out with their mail.

1. The tier switches on at 50 labelled examples (2 or more per topic) and 95% held-out accuracy.
2. `action_needed` mail always goes to the LLM and the assistant, even when tier 2 is sure.

## Addendum (M4.4b)
- The `model` JSON also holds `blocked` (action_needed topics, kept as classes but never answered), `profile` (per topic: most common intent and action level) and `embedding_model`.
- Trainings of one tenant and mailbox type are serialised by an advisory lock (`pg_advisory_xact_lock`), so versions never collide.
- The newest ACTIVE version is the one served; a model made with another embedding model is skipped.
