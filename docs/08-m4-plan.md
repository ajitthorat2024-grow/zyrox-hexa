# M4 plan: Understand

M4 is split into small PRs the same way as M3 (`docs/06-m3-plan.md`). Each PR stands alone, has
tests, and is reviewed before the next starts. Order follows risk: model plumbing first, then the
classifier that uses it, then the things the classifier's output feeds.

| PR | What | Done when |
| --- | --- | --- |
| 1 | `zyrox.llm`: client (fake, Ollama, vLLM), prompt files, G4 retry-once, G3 fence helper, `scripts/llm_check.py`, ADR-0011 | Client proven against fake servers; live check passes once Ollama is installed |
| 2 (done, ADR-0013) | Classifier tables (`classifications`, tenant topics), tier 1 rules, G3 masking, tier 3 LLM, `classify` job (queued today by spam check and by release), Inbox detail shows topic, intent, entities | A refund mail gets topic, intent and order id; with `LLM_MODE=fake` rules still classify; model failure sends to a person |
| 3 (done, ADR-0014) | Topic correction flow (`corrections` table, `POST /messages/{id}/correct`), example bank | A correction is saved, audited and shown |
| 4 | Fast ML tier (bge-m3 embeddings + scikit-learn), threshold per tenant | Confident mail skips the LLM |
| 5 | Identity resolver and read-only customer context (`customer_sources`) | Detail shows matched customer and refund record |
| 6 | Knowledge: `kb_documents`/`kb_chunks` with pgvector, indexing job, approve, retire, test query; S8 on the real API | A retired document is never used; test query cites the right section |
| 7 | Attachments: ClamAV, Docling, OCR (`extract_attachment` pool) | Infected files never reach the model |

Rules carried over: every handler idempotent; no mail text in logs, audit or exceptions; the LLM
has no tools; model output is schema-checked before anything acts on it; tenant data never crosses
tenants (few-shot examples come from the tenant's own bank).
