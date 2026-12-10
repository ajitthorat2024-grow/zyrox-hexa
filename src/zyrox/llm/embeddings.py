"""Embeddings with bge-m3 through Ollama (ADR-0011: one place talks to model servers).

Text goes in, a 1024-number vector comes out. Nothing is stored here and nothing is
logged: errors name only the exception class, like the chat client.
"""

import hashlib
from typing import Any, Protocol

import httpx

from zyrox.common.config import Settings, get_settings
from zyrox.llm.client import LlmUnavailable


class Embedder(Protocol):
    dimensions: int

    def embed(self, texts: list[str]) -> list[list[float]]: ...


class FakeEmbedder:
    """Deterministic vectors for tests and laptops without a model: same text, same vector."""

    def __init__(self, dimensions: int = 1024) -> None:
        self.dimensions = dimensions

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [self._one(text) for text in texts]

    def _one(self, text: str) -> list[float]:
        out: list[float] = []
        counter = 0
        while len(out) < self.dimensions:
            digest = hashlib.sha256(f"{counter}:{text}".encode()).digest()
            out.extend((byte - 127.5) / 127.5 for byte in digest)
            counter += 1
        return out[: self.dimensions]


class OllamaEmbedder:
    def __init__(self, settings: Settings, client: httpx.Client | None = None) -> None:
        self.model = settings.embeddings_model
        self.dimensions = settings.embeddings_dimensions
        self.http = client or httpx.Client(
            base_url=settings.embeddings_url or settings.llm_base_url,
            timeout=settings.llm_timeout_seconds,
        )

    def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        try:
            response = self.http.post("/api/embed", json={"model": self.model, "input": texts})
            response.raise_for_status()
            payload: Any = response.json()
        except (httpx.HTTPError, ValueError) as error:
            raise LlmUnavailable(f"embedding call failed ({type(error).__name__})") from None
        vectors = payload.get("embeddings") if isinstance(payload, dict) else None
        if (
            not isinstance(vectors, list)
            or len(vectors) != len(texts)
            or any(not isinstance(v, list) or len(v) != self.dimensions for v in vectors)
        ):
            raise LlmUnavailable("embedding server sent an unexpected answer")
        return [[float(x) for x in v] for v in vectors]


def get_embedder(settings: Settings | None = None, *, http: httpx.Client | None = None) -> Embedder:
    s = settings or get_settings()
    if s.llm_mode == "fake":
        return FakeEmbedder(s.embeddings_dimensions)
    return OllamaEmbedder(s, http)
