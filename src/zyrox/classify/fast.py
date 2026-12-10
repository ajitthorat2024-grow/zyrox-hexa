"""The fast ML tier, part 1 (ADR-0018, M4.4a): embeddings and training. Nothing here routes mail.

`embed_message` stores one embedding (numbers only) per email. `train` fits a per-tenant,
per-mailbox-type logistic regression on the tenant's labels (corrections and confirmations) and
stores it as plain JSON coefficients in `fast_models`. No mail text is logged or stored; the report
and logs hold topic names and counts only.
"""

import json
import logging
from dataclasses import dataclass
from typing import Any
from uuid import UUID

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import StratifiedKFold, cross_val_predict
from sqlalchemy import Engine
from sqlalchemy import text as sql
from sqlalchemy.orm import Session

from zyrox.common.db import tenant_session
from zyrox.llm import Embedder

log = logging.getLogger("zyrox.classify.fast")

MAX_TEXT_CHARS = 4000
MIN_LABELS = 50
MIN_PER_TOPIC = 2
MIN_ACCURACY = 0.95
MAX_FOLDS = 5
DEFAULT_THRESHOLD = 0.90
MAX_THRESHOLD = 0.99
MAX_ERROR_RATE = 0.05
SEED = 0


@dataclass(frozen=True)
class TrainReport:
    labelled: int
    topics: dict[str, int]
    accuracy: float
    threshold: float
    active: bool
    reason: str
    version: int


def _vector_literal(vector: list[float]) -> str:
    return "[" + ",".join(repr(float(x)) for x in vector) + "]"


def embed_message(
    session: Session, embedder: Embedder, tenant_id: UUID, message_id: UUID, text: str
) -> list[float]:
    """The message's embedding: the stored one, or a new one made from the (cleaned) text."""
    stored = session.execute(
        sql("select embedding::text from email_embeddings where message_id = :m"),
        {"m": message_id},
    ).scalar_one_or_none()
    if stored is not None:
        return [float(x) for x in json.loads(stored)]
    vector = embedder.embed([text[:MAX_TEXT_CHARS]])[0]
    session.execute(
        sql(
            "insert into email_embeddings (message_id, tenant_id, model, embedding)"
            " values (:m, :t, :model, cast(:v as vector)) on conflict (message_id) do nothing"
        ),
        {
            "m": message_id,
            "t": tenant_id,
            "model": str(getattr(embedder, "model", "unknown")),
            "v": _vector_literal(vector),
        },
    )
    return vector


# The newest topic label of each message (a correction or a "Topic is correct" confirmation), with
# its embedding. `needed_action` is true when the AI ever judged that message action_needed.
_LABELS = sql(
    "select distinct on (k.inbound_message_id) k.new_value as topic, e.embedding::text as vec,"
    " coalesce(c.action_level = 'action_needed', false) as needed_action"
    " from corrections k"
    " join email_embeddings e on e.message_id = k.inbound_message_id"
    " join inbound_messages m on m.id = k.inbound_message_id"
    " join channel_accounts a on a.id = m.channel_account_id"
    " left join classifications c on c.inbound_message_id = k.inbound_message_id"
    " where k.field = 'topic' and a.mailbox_type = :mt"
    " order by k.inbound_message_id, k.created_at desc"
)


def _threshold(proba: Any, y: Any, classes: Any) -> float:
    """Lowest threshold in 0.90..0.99 where the answers above it are wrong under 5% of the time."""
    top = proba.max(axis=1)
    wrong = classes[proba.argmax(axis=1)] != y
    for step in range(int(DEFAULT_THRESHOLD * 100), int(MAX_THRESHOLD * 100) + 1):
        level = step / 100
        answered = top >= level
        if answered.any() and wrong[answered].mean() < MAX_ERROR_RATE:
            return level
    return MAX_THRESHOLD


def _fit(x: Any, y: Any, counts: dict[str, int], seed: int) -> tuple[float, float, dict[str, Any]]:
    folds = min(MAX_FOLDS, min(counts.values()))
    splitter = StratifiedKFold(n_splits=folds, shuffle=True, random_state=seed)
    classifier = LogisticRegression(max_iter=1000, random_state=seed)
    proba = cross_val_predict(classifier, x, y, cv=splitter, method="predict_proba")
    classes = np.array(sorted(counts))
    accuracy = float((classes[proba.argmax(axis=1)] == y).mean())
    classifier.fit(x, y)
    weights, intercepts = classifier.coef_, classifier.intercept_
    if len(classes) == 2:  # one sigmoid row becomes two softmax rows that give the same answer
        weights, intercepts = (
            np.vstack([-weights[0], weights[0]]) / 2,
            np.array([-intercepts[0], intercepts[0]]) / 2,
        )
    model = {
        "topics": [str(c) for c in classifier.classes_],
        "weights": weights.tolist(),
        "intercepts": [float(b) for b in intercepts],
    }
    return accuracy, _threshold(proba, y, classes), model


def train(engine: Engine, tenant_id: UUID, mailbox_type: str, *, seed: int = SEED) -> TrainReport:
    """Train and store the next model version; `active` only if it meets the cold-start bar."""
    with tenant_session(engine, tenant_id) as session:
        rows = session.execute(_LABELS, {"mt": mailbox_type}).all()
        version = session.execute(
            sql("select coalesce(max(version), 0) + 1 from fast_models where mailbox_type = :mt"),
            {"mt": mailbox_type},
        ).scalar_one()
    action = {r.topic for r in rows if r.needed_action}
    counts: dict[str, int] = {}
    for r in rows:
        if r.topic not in action:
            counts[r.topic] = counts.get(r.topic, 0) + 1
    thin = sorted(t for t, n in counts.items() if n < MIN_PER_TOPIC)
    counts = {t: n for t, n in sorted(counts.items()) if n >= MIN_PER_TOPIC}
    notes = []
    if action:
        notes.append("left out, needed action: " + ", ".join(sorted(action)))
    if thin:
        notes.append(f"left out, under {MIN_PER_TOPIC} examples: " + ", ".join(thin))
    usable = sum(counts.values())
    accuracy, threshold = 0.0, DEFAULT_THRESHOLD
    model: dict[str, Any] = {}
    if usable < MIN_LABELS or len(counts) < 2:
        notes.insert(0, f"not enough labels ({usable} usable of {MIN_LABELS})")
    else:
        keep = [r for r in rows if r.topic in counts]
        x = np.array([json.loads(r.vec) for r in keep], dtype=float)
        y = np.array([r.topic for r in keep])
        accuracy, threshold, model = _fit(x, y, counts, seed)
        if accuracy < MIN_ACCURACY:
            notes.insert(0, f"accuracy {accuracy:.2f} is below {MIN_ACCURACY}")
    active = bool(model) and accuracy >= MIN_ACCURACY
    reason = "; ".join(["ready", *notes] if active else notes)
    with tenant_session(engine, tenant_id) as session:
        session.execute(
            sql(
                "insert into fast_models (tenant_id, mailbox_type, version, trained_on, accuracy,"
                " threshold, active, topics, model) values (:t, :mt, :v, :n, :acc, :thr, :act,"
                " cast(:topics as jsonb), cast(:model as jsonb))"
            ),
            {
                "t": tenant_id,
                "mt": mailbox_type,
                "v": version,
                "n": usable,
                "acc": accuracy,
                "thr": threshold,
                "act": active,
                "topics": json.dumps(counts if active else {}),
                "model": json.dumps(model),
            },
        )
    log.info(
        "fast tier trained tenant=%s mailbox=%s version=%s labels=%s usable=%s active=%s",
        tenant_id,
        mailbox_type,
        version,
        len(rows),
        usable,
        active,
    )
    return TrainReport(len(rows), counts, accuracy, threshold, active, reason, int(version))
