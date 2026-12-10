"""Embeddings with bge-m3 against a fake model server: no network, no model."""

from typing import Any

import httpx
import pytest

from zyrox.common.config import Settings
from zyrox.llm import FakeEmbedder, LlmUnavailable, OllamaEmbedder, get_embedder

PRIVATE_TEXT = "please refund order blue-heron-42"


def settings(mode: str = "ollama") -> Settings:
    return Settings(llm_mode=mode, llm_base_url="http://model.test", embeddings_dimensions=4)


def server(handler: Any) -> httpx.Client:
    return httpx.Client(base_url="http://model.test", transport=httpx.MockTransport(handler))


def test_texts_go_to_bge_m3_and_vectors_come_back_in_order() -> None:
    seen: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        import json

        seen.append({"path": request.url.path, **json.loads(request.content)})
        return httpx.Response(200, json={"embeddings": [[1, 0, 0, 0], [0, 1, 0, 0]]})

    vectors = get_embedder(settings(), http=server(handler)).embed(["a", "b"])
    assert vectors == [[1.0, 0, 0, 0], [0, 1.0, 0, 0]]
    assert seen == [{"path": "/api/embed", "model": "bge-m3", "input": ["a", "b"]}]


def test_no_texts_means_no_call() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("must not call the server")

    assert OllamaEmbedder(settings(), server(handler)).embed([]) == []


@pytest.mark.parametrize(
    "answer",
    [{"embeddings": [[1, 2]]}, {"embeddings": []}, {"nope": 1}, ["x"]],
)
def test_a_wrong_shaped_answer_is_refused(answer: Any) -> None:
    client = server(lambda r: httpx.Response(200, json=answer))
    with pytest.raises(LlmUnavailable):
        OllamaEmbedder(settings(), client).embed(["a"])


def test_a_server_error_names_only_the_error_class_never_the_text() -> None:
    client = server(lambda r: httpx.Response(500, text=PRIVATE_TEXT))
    with pytest.raises(LlmUnavailable) as caught:
        OllamaEmbedder(settings(), client).embed([PRIVATE_TEXT])
    assert PRIVATE_TEXT not in str(caught.value)


def test_fake_mode_gives_the_same_vector_for_the_same_text() -> None:
    embedder = get_embedder(Settings(llm_mode="fake"))
    assert isinstance(embedder, FakeEmbedder)
    first, again, other = embedder.embed(["hello", "hello", "bye"])
    assert first == again != other
    assert len(first) == 1024
