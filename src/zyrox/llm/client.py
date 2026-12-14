"""The one LLM client (ADR-0011). Everything that talks to a model goes through `LlmClient`.

`complete_json` asks for JSON that matches a Pydantic model and checks it (guardrail G4): invalid
output is retried once, then `LlmOutputInvalid` is raised so the caller sends the message to a
person. Nothing here logs or stores prompt or answer text: logs carry the prompt id and version,
the model, timings and token counts only, and exceptions carry no model output.

Backends: `fake` (tests and laptops without a model), `ollama` (local Qwen), `vllm` (an
OpenAI-compatible server). The email pipeline gives the model no tools: it returns data only.
"""

import json
import logging
import time
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol, TypeVar

import httpx
from pydantic import BaseModel, ValidationError

from zyrox.common.config import Settings, get_settings
from zyrox.guardrails.redact import redact
from zyrox.llm import prompts

log = logging.getLogger("zyrox.llm")

T = TypeVar("T", bound=BaseModel)
Message = dict[str, str]
NUM_CTX = 8192
RETRIES_ON_INVALID = 1


class LlmUnavailable(Exception):
    """The model server could not be reached or answered with an error. Retry the job later."""

    pii: Mapping[str, int] = {}  # items hidden in the failed call (counts only)


class LlmOutputInvalid(Exception):
    """The model answered, but not with JSON that fits the schema, even after one retry."""

    pii: Mapping[str, int] = {}  # items hidden in the failed call (counts only)


class Reply(BaseModel):
    text: str
    prompt_tokens: int = 0
    completion_tokens: int = 0


class Backend(Protocol):
    name: str

    def chat(
        self, messages: list[Message], schema: dict[str, Any], temperature: float = 0.0
    ) -> Reply: ...


class FakeBackend:
    """Answers from a function the caller supplies. With none, it says there is no model."""

    name = "fake"

    def __init__(self, responder: Callable[[list[Message], dict[str, Any]], str] | None = None):
        self._responder = responder
        self.calls = 0
        self.temperatures: list[float] = []

    def chat(
        self, messages: list[Message], schema: dict[str, Any], temperature: float = 0.0
    ) -> Reply:
        self.calls += 1
        self.temperatures.append(temperature)
        if self._responder is None:
            raise LlmUnavailable("LLM_MODE=fake has no model; set LLM_MODE=ollama to use one")
        return Reply(text=self._responder(messages, schema))


class _Http:
    def __init__(self, settings: Settings, client: httpx.Client | None) -> None:
        self.model = settings.llm_model
        self.http = client or httpx.Client(
            base_url=settings.llm_base_url.rstrip("/"),
            timeout=settings.llm_timeout_seconds,
        )

    def post(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        try:
            response = self.http.post(path, json=body)
            response.raise_for_status()
            payload = response.json()
        except (httpx.HTTPError, ValueError) as error:
            # Only the class name: the error text can quote the request or the answer.
            raise LlmUnavailable(f"model server call failed ({type(error).__name__})") from None
        if not isinstance(payload, dict):
            raise LlmUnavailable("model server sent an unexpected answer")
        return payload


class OllamaBackend(_Http):
    name = "ollama"

    def chat(
        self, messages: list[Message], schema: dict[str, Any], temperature: float = 0.0
    ) -> Reply:
        body = self.post(
            "/api/chat",
            {
                "model": self.model,
                "messages": messages,
                "stream": False,
                "format": schema,  # structured output
                "options": {"temperature": temperature, "num_ctx": NUM_CTX},
            },
        )
        try:
            return Reply(
                text=str(body["message"]["content"]),
                prompt_tokens=int(body.get("prompt_eval_count", 0)),
                completion_tokens=int(body.get("eval_count", 0)),
            )
        except (KeyError, TypeError, ValueError):
            raise LlmUnavailable("model server sent an unexpected answer") from None


class VllmBackend(_Http):
    name = "vllm"

    def chat(
        self, messages: list[Message], schema: dict[str, Any], temperature: float = 0.0
    ) -> Reply:
        body = self.post(
            "/v1/chat/completions",
            {
                "model": self.model,
                "messages": messages,
                "temperature": temperature,
                "response_format": {
                    "type": "json_schema",
                    "json_schema": {"name": "answer", "schema": schema},
                },
            },
        )
        try:
            usage = body.get("usage") or {}
            return Reply(
                text=str(body["choices"][0]["message"]["content"]),
                prompt_tokens=int(usage.get("prompt_tokens", 0)),
                completion_tokens=int(usage.get("completion_tokens", 0)),
            )
        except (KeyError, IndexError, TypeError, ValueError):
            raise LlmUnavailable("model server sent an unexpected answer") from None


@dataclass(frozen=True)
class CallInfo:
    """What one `complete_json` call cost. Numbers only: never any text."""

    attempts: int
    latency_ms: int
    prompt_tokens: int
    completion_tokens: int
    # Items hidden before the model saw the text: class name -> count (positive only, never text).
    # All attempts of one call share the same masked text, so a retry does not count again.
    pii: Mapping[str, int] = field(default_factory=dict)


class LlmClient:
    def __init__(self, backend: Backend, model: str, prompt_dir: Path | None = None) -> None:
        self.backend = backend
        self.model = model
        self._prompt_dir = prompt_dir

    def complete_json(
        self,
        prompt_id: str,
        data: dict[str, Any],
        schema: type[T],
        *,
        temperature: float = 0.0,
        known_names: Sequence[str] = (),
    ) -> T:
        return self.complete_json_traced(
            prompt_id, data, schema, temperature=temperature, known_names=known_names
        )[0]

    def complete_json_traced(
        self,
        prompt_id: str,
        data: dict[str, Any],
        schema: type[T],
        *,
        temperature: float = 0.0,
        known_names: Sequence[str] = (),
    ) -> tuple[T, CallInfo]:
        """Like `complete_json`, also saying how many tries and how long it took."""
        prompt = prompts.load(prompt_id, self._prompt_dir)
        # ADR-0024: the model never sees raw personal data
        data, hidden = _masked(prompt, data, known_names)
        messages: list[Message] = [
            {"role": "system", "content": prompt.render_system(data)},
            {"role": "user", "content": prompt.render_user(data)},
        ]
        json_schema = schema.model_json_schema()
        spent_ms = tokens_in = tokens_out = 0
        for attempt in range(RETRIES_ON_INVALID + 1):
            started = time.monotonic()
            try:
                reply = self.backend.chat(messages, json_schema, temperature)
            except LlmUnavailable as error:
                error.pii = hidden
                raise
            took = int((time.monotonic() - started) * 1000)
            spent_ms += took
            tokens_in += reply.prompt_tokens
            tokens_out += reply.completion_tokens
            log.info(
                "llm_call prompt=%s v=%d backend=%s model=%s ms=%d in=%d out=%d attempt=%d",
                prompt.id,
                prompt.version,
                self.backend.name,
                self.model,
                took,
                reply.prompt_tokens,
                reply.completion_tokens,
                attempt + 1,
            )
            try:
                answer = schema.model_validate_json(reply.text)  # G4: the schema is the gate
                return answer, CallInfo(attempt + 1, spent_ms, tokens_in, tokens_out, pii=hidden)
            except (ValidationError, json.JSONDecodeError):
                log.warning("llm_invalid_output prompt=%s attempt=%d", prompt.id, attempt + 1)
        invalid = LlmOutputInvalid(f"prompt '{prompt.id}' gave no valid answer")
        invalid.pii = hidden
        raise invalid


def _masked(
    prompt: prompts.Prompt, data: dict[str, Any], known_names: Sequence[str]
) -> tuple[dict[str, Any], dict[str, int]]:
    """A copy of `data` with every field the prompt declares untrusted redacted, before the first
    attempt, so every retry sends the same masked text, and how many items of each class were
    hidden (counts only). This is the one masking pass: callers pass raw text (fenced) and the
    sender and customer names in `known_names`."""
    out = dict(data)
    counts: Counter[str] = Counter()
    for name in prompt.untrusted:
        if name not in data:
            raise prompts.PromptError(f"missing value for untrusted placeholder '{name}'")
        result = redact(str(data[name]), known_names=known_names)
        out[name] = result.text
        counts.update({k: v for k, v in result.counts.items() if v > 0})
    return out, dict(counts)


def get_client(
    settings: Settings | None = None,
    *,
    http: httpx.Client | None = None,
    fake: FakeBackend | None = None,
) -> LlmClient:
    s = settings or get_settings()
    backend: Backend
    if s.llm_mode == "ollama":
        backend = OllamaBackend(s, http)
    elif s.llm_mode == "vllm":
        backend = VllmBackend(s, http)
    else:
        backend = fake or FakeBackend()
    return LlmClient(backend, s.llm_model)
