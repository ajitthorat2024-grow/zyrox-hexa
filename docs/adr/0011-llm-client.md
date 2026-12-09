# ADR-0011: LLM client and prompt files (M4 PR 1)

Status: accepted. Date: 2026-12-09.

## Decision

- **One client.** `zyrox.llm.get_client()` returns an `LlmClient` with `complete_json(prompt_id,
  data, schema)`. Backends chosen by `LLM_MODE`: `fake` (default: tests and machines without a
  model), `ollama` (`POST /api/chat`, `format` = the Pydantic JSON schema, temperature 0,
  `num_ctx` 8192) and `vllm` (OpenAI-compatible `/v1/chat/completions`, `response_format`
  json_schema, temperature 0). Plain `httpx`, no vendor SDK, as for Gmail (ADR-0009).
- **Synchronous.** The worker runs sync handlers; an async client would add nothing yet.
- **G4 at the client.** The answer is validated with the schema. Invalid JSON or a schema miss is
  retried once, then `LlmOutputInvalid` is raised: the caller sends the message to a person. A
  server that cannot be reached or answers with an error raises `LlmUnavailable`: the job retries.
- **Fake mode has no model.** With no responder it raises `LlmUnavailable` instead of inventing an
  answer. The classifier (next PR) must work from rules alone in this mode.
- **Prompts** are `prompts/<id>.yaml` with `id`, integer `version`, `system`, `user`; `{{name}}`
  placeholders, one rendering pass (a value that looks like a placeholder is not expanded). A
  missing value is an error, not an empty string. Every call logs the prompt id and version.
- **G3 fencing helper.** `fence(text, tag)` wraps untrusted text in `<tag>…</tag>` and breaks any
  open or close of that tag inside it with a zero-width space, so mail cannot close the fence. PII
  masking and the injection score come in the classifier PR; the model still gets no tools.
- **No text in logs or errors.** Logs: prompt id and version, backend, model, milliseconds,
  token counts, attempt number. Exceptions carry the class name of the transport error, never the
  request or answer. A test checks both.

## Not decided here

- Auth for vLLM (no key is sent yet), streaming for chat (M6), Langfuse spans and the cost meter
  (M7: the call site in `complete_json` is where they attach).
- **Ollama is not installed on the development laptop yet**, so this PR is proven against fake
  servers only. Run `python -m scripts.llm_check` with `LLM_MODE=ollama` after installing Ollama
  and `ollama pull qwen3:4b-instruct`.
