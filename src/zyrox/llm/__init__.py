"""LLM client, prompt loader, JSON schemas (ADR-0011)."""

from zyrox.llm.client import (
    CallInfo,
    FakeBackend,
    LlmClient,
    LlmOutputInvalid,
    LlmUnavailable,
    get_client,
)
from zyrox.llm.embeddings import Embedder, FakeEmbedder, OllamaEmbedder, get_embedder
from zyrox.llm.prompts import Prompt, PromptError, fence, load

__all__ = [
    "CallInfo",
    "Embedder",
    "FakeBackend",
    "FakeEmbedder",
    "LlmClient",
    "LlmOutputInvalid",
    "LlmUnavailable",
    "OllamaEmbedder",
    "Prompt",
    "PromptError",
    "fence",
    "get_client",
    "get_embedder",
    "load",
]
