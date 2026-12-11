"""The fast ML tier (ADR-0018, M4.4a/b): embeddings, training, and the model the classify step asks.

`ensure_vector` stores one embedding (numbers only) per email. `train` fits a per-tenant,
per-mailbox-type logistic regression on the tenant's labels (corrections and confirmations) and
stores it as plain JSON coefficients in `fast_models`. No mail text is logged or stored; the report
and logs hold topic names and counts only.
"""

import json
import logging
from collections import Counter
from dataclasses import dataclass
from typing import Any
from uuid import UUID

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import StratifiedKFold, cross_val_predict
from sqlalchemy import Engine
from sqlalchemy import text as sql
from sqlalchemy.orm import Session

from zyrox.classify.topics import ACTION_LEVELS, intents_for
from zyrox.common.db import tenant_session
from zyrox.llm import Embedder
from zyrox.queue import Handler, Job, PermanentError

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


def stored_vector(session: Session, message_id: UUID) -> list[float] | None:
    """The message's stored embedding, or None."""
    stored = session.execute(
        sql("select embedding::text from email_embeddings where message_id = :m"),
        {"m": message_id},
    ).scalar_one_or_none()
    return None if stored is None else [float(x) for x in json.loads(stored)]


def save_vector(
    session: Session, embedder: Embedder, tenant_id: UUID, message_id: UUID, vector: list[float]
) -> None:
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


def ensure_vector(
    engine: Engine, embedder: Embedder, tenant_id: UUID, message_id: UUID, text: str
) -> list[float] | None:
    """The message's embedding: stored, or made now. No database session is open while embedding.

    Any failure returns None (the mail then goes on to rules and the model); only the exception
    class is logged.
    """
    try:
        with tenant_session(engine, tenant_id) as session:
            found = stored_vector(session, message_id)
        if found is not None:
            return found
        vector = embedder.embed([text[:MAX_TEXT_CHARS]])[0]
        with tenant_session(engine, tenant_id) as session:
            save_vector(session, embedder, tenant_id, message_id, vector)
        return vector
    except Exception as error:
        log.warning("embedding skipped id=%s reason=%s", message_id, type(error).__name__)
        return None


@dataclass(frozen=True)
class FastModel:
    topics: list[str]
    weights: Any
    intercepts: Any
    threshold: float
    blocked: frozenset[str]
    profile: dict[str, Any]
    embedding_model: str

    def predict(self, vector: list[float]) -> tuple[str, float] | None:
        """The top topic and its probability, only if it is sure and allowed to be answered."""
        scores = np.asarray(self.weights) @ np.asarray(vector, dtype=float) + self.intercepts
        scores = np.exp(scores - scores.max())
        proba = scores / scores.sum()
        best = int(proba.argmax())
        topic, probability = self.topics[best], float(proba[best])
        entry = self.profile.get(topic)
        if (
            probability < self.threshold
            or topic in self.blocked
            or entry is None
            or entry.get("action_level") == "action_needed"
        ):
            return None
        return topic, probability


def _valid_profile(profile: dict[str, Any], mailbox_type: str) -> dict[str, Any]:
    """Only the entries whose intent and action level are known; others go to the LLM."""
    intents = set(intents_for(mailbox_type))
    return {
        topic: entry
        for topic, entry in profile.items()
        if isinstance(entry, dict)
        and entry.get("intent") in intents
        and entry.get("action_level") in ACTION_LEVELS
    }


def _unusable(mailbox_type: str, reason: str) -> None:
    log.warning("fast model unusable mailbox=%s reason=%s", mailbox_type, reason)


def load(session: Session, mailbox_type: str) -> FastModel | None:
    """The newest ACTIVE model of this mailbox type (RLS gives the tenant); None if unusable."""
    row = session.execute(
        sql(
            "select threshold, model::text as model from fast_models"
            " where mailbox_type = :mt and active order by version desc limit 1"
        ),
        {"mt": mailbox_type},
    ).one_or_none()
    if row is None:
        return None
    try:
        body = json.loads(row.model)
        if "profile" not in body:  # a 4a model: unusable until retrained
            return None
        if not isinstance(body["profile"], dict):
            _unusable(mailbox_type, "profile_shape")
            return None
        topics = body["topics"]
        if not isinstance(topics, list) or not isinstance(body["weights"], list):
            _unusable(mailbox_type, "shape")
            return None
        weights = np.array(body["weights"], dtype=float)
        intercepts = np.array(body["intercepts"], dtype=float)
        if (
            weights.ndim != 2
            or weights.shape[0] != len(topics)
            or intercepts.shape != (len(topics),)
        ):
            _unusable(mailbox_type, "shape")
            return None
        threshold = float(row.threshold)
        if not (
            np.isfinite(weights).all() and np.isfinite(intercepts).all() and np.isfinite(threshold)
        ):
            _unusable(mailbox_type, "non_finite")
            return None
        blocked = body.get("blocked", [])
        if not isinstance(blocked, list) or not all(isinstance(b, str) for b in blocked):
            _unusable(mailbox_type, "blocked_shape")
            return None
        profile = _valid_profile(body["profile"], mailbox_type)
        if not profile:
            _unusable(mailbox_type, "no_valid_profile")
            return None
        return FastModel(
            [str(t) for t in topics],
            weights,
            intercepts,
            threshold,
            frozenset(blocked),
            profile,
            str(body.get("embedding_model", "")),
        )
    except (KeyError, TypeError, ValueError, AttributeError) as error:
        _unusable(mailbox_type, type(error).__name__)
        return None


# The newest topic label of each message (a correction or a "Topic is correct" confirmation), with
# its embedding. `needed_action` is true when the AI ever judged that message action_needed.
_LABELS = sql(
    "select distinct on (k.inbound_message_id) k.new_value as topic, e.embedding::text as vec,"
    " e.model as embedding_model, c.intent, c.action_level,"
    " coalesce(c.action_level = 'action_needed', false) as needed_action"
    " from corrections k"
    " join email_embeddings e on e.message_id = k.inbound_message_id"
    " join inbound_messages m on m.id = k.inbound_message_id"
    " join channel_accounts a on a.id = m.channel_account_id"
    " left join classifications c on c.inbound_message_id = k.inbound_message_id"
    " where k.field = 'topic' and k.source <> 'synthetic_eval' and a.mailbox_type = :mt"
    " order by k.inbound_message_id, (k.source = 'human') desc, k.created_at desc"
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


def _common(values: list[str]) -> str | None:
    """The most common value; ties go to the first by name."""
    counts = Counter(values)
    return min(counts, key=lambda v: (-counts[v], v)) if counts else None


def _profile(rows: list[Any]) -> dict[str, dict[str, str | None]]:
    profile: dict[str, dict[str, str | None]] = {}
    for topic in sorted({r.topic for r in rows}):
        mine = [r for r in rows if r.topic == topic]
        intent = _common([r.intent for r in mine if r.intent])
        if intent is not None:
            level = _common([r.action_level for r in mine if r.action_level])
            profile[topic] = {"intent": intent, "action_level": level}
    return profile


def train(engine: Engine, tenant_id: UUID, mailbox_type: str, *, seed: int = SEED) -> TrainReport:
    """Train and store the next model version; `active` only if it meets the cold-start bar.

    Everything runs in one transaction under a per-tenant, per-mailbox advisory lock, so two
    trainings queue up: the second reads the labels the first left and takes the next version.
    """
    with tenant_session(engine, tenant_id) as session:
        session.execute(
            sql("select pg_advisory_xact_lock(hashtextextended(:k, 0))"),
            {"k": f"fast_model:{tenant_id}:{mailbox_type}"},
        )
        read = session.execute(_LABELS, {"mt": mailbox_type}).all()
        chosen = _common([str(r.embedding_model) for r in read])
        rows = [r for r in read if str(r.embedding_model) == chosen]
        blocked = {r.topic for r in rows if r.needed_action}
        counts: dict[str, int] = {}
        for r in rows:
            counts[r.topic] = counts.get(r.topic, 0) + 1
        thin = sorted(t for t, n in counts.items() if n < MIN_PER_TOPIC)
        counts = {t: n for t, n in sorted(counts.items()) if n >= MIN_PER_TOPIC}
        eligible = {t: n for t, n in counts.items() if t not in blocked}
        notes = []
        if blocked & set(counts):
            notes.append(
                "never answered, needed action: " + ", ".join(sorted(blocked & set(counts)))
            )
        if blocked - set(counts):
            notes.append(
                "still blocked, under 2 examples: " + ", ".join(sorted(blocked - set(counts)))
            )
        if len(read) > len(rows):
            notes.append(f"left out, made by another embedding model: {len(read) - len(rows)}")
        if thin:
            notes.append(f"left out, under {MIN_PER_TOPIC} examples: " + ", ".join(thin))
        usable = sum(eligible.values())
        accuracy, threshold = 0.0, DEFAULT_THRESHOLD
        model: dict[str, Any] = {}
        if usable < MIN_LABELS or len(eligible) < 2:
            notes.insert(0, f"not enough labels ({usable} usable of {MIN_LABELS})")
        else:
            keep = [r for r in rows if r.topic in counts]
            x = np.array([json.loads(r.vec) for r in keep], dtype=float)
            y = np.array([r.topic for r in keep])
            accuracy, threshold, model = _fit(x, y, counts, seed)
            model["blocked"] = sorted(blocked)
            model["profile"] = _profile(keep)
            model["embedding_model"] = chosen or ""
            if accuracy < MIN_ACCURACY:
                notes.insert(0, f"accuracy {accuracy:.2f} is below {MIN_ACCURACY}")
        active = bool(model) and accuracy >= MIN_ACCURACY
        reason = "; ".join(["ready", *notes] if active else notes)
        version = session.execute(
            sql("select coalesce(max(version), 0) + 1 from fast_models where mailbox_type = :mt"),
            {"mt": mailbox_type},
        ).scalar_one()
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
                "topics": json.dumps(eligible if active else {}),
                "model": json.dumps(model),
            },
        )
    log.info(
        "fast tier trained tenant=%s mailbox=%s version=%s labels=%s usable=%s active=%s",
        tenant_id,
        mailbox_type,
        version,
        len(read),
        usable,
        active,
    )
    return TrainReport(len(read), eligible, accuracy, threshold, active, reason, int(version))


def make_handler(engine: Engine) -> Handler:
    """The `train_fast_tier` job: retrain one mailbox type for the job's tenant."""

    def handle(_session: Session, job: Job) -> None:
        mailbox_type = job.payload.get("mailbox_type")
        if mailbox_type not in ("company", "personal"):
            raise PermanentError("unknown mailbox type")
        train(engine, job.tenant_id, mailbox_type)

    return handle
