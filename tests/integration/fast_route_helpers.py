"""Helpers for the M4.4b fast-tier tests: crafted models, profiled labels, embedders."""

import json
import random
from collections.abc import Mapping
from uuid import UUID, uuid4

from sqlalchemy import Engine, text

from tests.integration.fast_helpers import (
    DIMENSIONS,
    add_account,
    add_embedding,
    add_message,
    cluster_vector,
    user_of,
)
from zyrox.llm import FakeEmbedder, LlmUnavailable

MODEL_NAME = "bge-m3"
SECRET_WORDS = "invented-secret-words-for-a-failing-embedder"  # noqa: S105 (invented words, not a secret)


class CountingEmbedder:
    dimensions = DIMENSIONS
    model = MODEL_NAME

    def __init__(self, model: str = MODEL_NAME) -> None:
        self.model = model
        self.calls: list[list[str]] = []
        self._fake = FakeEmbedder()

    def embed(self, texts: list[str]) -> list[list[float]]:
        self.calls.append(list(texts))
        return self._fake.embed(texts)


class DownEmbedder:
    dimensions = DIMENSIONS
    model = MODEL_NAME

    def embed(self, texts: list[str]) -> list[list[float]]:
        raise LlmUnavailable(f"embedding call failed ({SECRET_WORDS})")


def crafted_model(
    topics: tuple[str, str] = ("Delivery", "Billing"),
    *,
    blocked: list[str] | None = None,
    profile: Mapping[str, Mapping[str, str | None]] | None = None,
    embedding_model: str = MODEL_NAME,
    with_profile: bool = True,
    mailbox_type: str = "company",
) -> dict[str, object]:
    """A two-topic model by hand. A vector from `cluster_vector(0 or 1)` gives probability ~1.0.

    The default profile uses intents that exist for `mailbox_type`.
    """
    intents = (
        ("DELIVERY_ISSUE", "INVOICE_REQUEST")
        if mailbox_type == "company"
        else ("NEEDS_REPLY", "PAYMENT_DUE")
    )
    first = [0.0] * DIMENSIONS
    second = [0.0] * DIMENSIONS
    for position in range(0, 4):
        first[position] = 3.0
    for position in range(4, 8):
        second[position] = 3.0
    body: dict[str, object] = {
        "topics": list(topics),
        "weights": [first, second],
        "intercepts": [0.0, 0.0],
        "embedding_model": embedding_model,
    }
    if with_profile:
        body["blocked"] = blocked or []
        body["profile"] = profile or {
            topics[0]: {"intent": intents[0], "action_level": "info_only"},
            topics[1]: {"intent": intents[1], "action_level": "info_only"},
        }
    return body


def insert_model(
    owner: Engine,
    tenant: UUID,
    *,
    mailbox_type: str = "company",
    version: int = 1,
    active: bool = True,
    threshold: float = 0.9,
    model: dict[str, object] | None = None,
) -> None:
    body = model or crafted_model(mailbox_type=mailbox_type)
    with owner.begin() as c:
        c.execute(
            text(
                "insert into fast_models (tenant_id, mailbox_type, version, trained_on, accuracy,"
                " threshold, active, topics, model) values (:t, :mt, :v, 50, 0.97, :thr, :act,"
                " cast(:topics as jsonb), cast(:model as jsonb))"
            ),
            {
                "t": tenant,
                "mt": mailbox_type,
                "v": version,
                "thr": threshold,
                "act": active,
                "topics": json.dumps({t: 25 for t in body["topics"]}),  # type: ignore[attr-defined]  # Pool has checkedout at run time
                "model": json.dumps(body),
            },
        )


def seed_profiled(
    owner: Engine,
    tenant: UUID,
    spec: dict[str, list[tuple[str, str, int]]],
    *,
    mailbox_type: str = "company",
    seed_value: int = 11,
) -> None:
    """Labelled, embedded mail. `spec`: topic -> [(AI intent, AI action level, how many), ...]."""
    rng = random.Random(seed_value)  # noqa: S311 (test data, not security)
    account = add_account(owner, tenant, mailbox_type)
    user = user_of(owner, tenant)
    for index, (topic, groups) in enumerate(spec.items()):
        for intent, level, count in groups:
            for _ in range(count):
                message = add_message(owner, tenant, account)
                add_embedding(owner, tenant, message, cluster_vector(index, rng))
                with owner.begin() as c:
                    c.execute(
                        text(
                            "insert into classifications (tenant_id, inbound_message_id, topic,"
                            " intent, confidence, method, action_level) values (:t, :m, :topic,"
                            " :i, 0.9, 'llm', :lvl)"
                        ),
                        {"t": tenant, "m": message, "topic": topic, "i": intent, "lvl": level},
                    )
                    c.execute(
                        text(
                            "insert into corrections (tenant_id, inbound_message_id, user_id,"
                            " field, old_value, new_value, reason) values (:t, :m, :u, 'topic',"
                            " 'Zz_old', :topic, 'invented reason')"
                        ),
                        {"t": tenant, "m": message, "u": user, "topic": topic},
                    )


def store_vector(owner: Engine, tenant: UUID, message: UUID, index: int) -> None:
    add_embedding(owner, tenant, message, cluster_vector(index, random.Random(uuid4().int)))  # noqa: S311 (test data, not security)


def half_way_vector() -> list[float]:
    """Equally close to topic 0 and topic 1 of a crafted model: probability about 0.5 each."""
    vector = [0.0] * DIMENSIONS
    for position in range(0, 8):
        vector[position] = 5.0
    return vector


def vec(index: int, seed_value: int = 5) -> list[float]:
    """A confident vector for topic number `index` (a fixed seed keeps it repeatable)."""
    return cluster_vector(index, random.Random(seed_value))  # noqa: S311 (test data, not security)
