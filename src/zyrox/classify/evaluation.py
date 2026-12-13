"""Score the classifier against labels people gave through the corrections API (ADR-0015).

A label is the newest topic correction (or confirmation) on a message. Scoring runs the classifier
again on those messages with the current prompt and model, so a prompt change can be judged before
anyone relies on it. `stored=True` instead scores what the AI said the first time, without calling
the model. The report holds topic names and counts only: no subject, sender or body leaves here.
"""

import hashlib
import json
import time
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol
from uuid import UUID

from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from zyrox.classify.fast import FastModel, stored_vector
from zyrox.classify.fast import load as load_fast
from zyrox.classify.known_names import known_names_from
from zyrox.classify.service import decide
from zyrox.classify.topics import descriptions, ensure_topics
from zyrox.common.db import tenant_session
from zyrox.common.storage import ObjectStore
from zyrox.llm import LlmClient, LlmUnavailable

NO_ANSWER = "(no answer)"
SOURCE_LINES = [
    ("human", "human labels"),
    ("synthetic", "synthetic labels (train)"),
    ("synthetic_eval", "synthetic labels (held out)"),
]
# Label source -> the prefix of its eval_runs columns.
SOURCE_COLUMNS = [("human", "human"), ("synthetic", "synthetic"), ("synthetic_eval", "held_out")]


class _Row(Protocol):
    @property
    def id(self) -> UUID: ...
    @property
    def method(self) -> str | None: ...


@dataclass
class Report:
    labelled: int = 0
    correct: int = 0
    no_answer: int = 0
    needs_person: int = 0
    seconds: float = 0.0
    calls: int = 0
    confusion: Counter[tuple[str, str]] = field(default_factory=Counter)
    # Of the messages the classifier trusted ("auto") and those it sent to a person: how many, how
    # many right. Only filled by a live run, which is the only one that has a routing decision.
    routed: dict[str, list[int]] = field(default_factory=dict)
    # Method (rule, ml, llm, ...) -> [messages, correct].
    by_method: dict[str, list[int]] = field(default_factory=dict)
    # Label source (human, synthetic, synthetic_eval) -> [messages, correct].
    by_source: dict[str, list[int]] = field(default_factory=dict)
    # True when only some labelled mail was scored (--only-method or --sample).
    partial: bool = False
    # The model tag and prompt version of the first live AI answer; None for a stored run.
    model: str | None = None
    prompt_version: int | None = None

    @property
    def accuracy(self) -> float:
        return self.correct / self.labelled if self.labelled else 0.0

    @property
    def average_seconds(self) -> float:
        return self.seconds / self.calls if self.calls else 0.0


def score(pairs: list[tuple[str, str]]) -> Report:
    """Pairs of (label, prediction). A prediction of NO_ANSWER counts as wrong."""
    report = Report()
    for truth, predicted in pairs:
        report.labelled += 1
        report.correct += truth == predicted
        report.no_answer += predicted == NO_ANSWER
        report.confusion[(truth, predicted)] += 1
    return report


def select_for_eval[T: _Row](
    rows: Sequence[T],
    *,
    only_method: str | None = None,
    sample: int | None = None,
    seed: int = 0,
) -> list[T]:
    """Keep rows stored with `only_method`, then a seeded sample of `sample` of them.

    The sample ranks rows by a hash of (seed, id), so it is the same for the same seed whatever
    order the rows arrive in. Input order is kept for the rows chosen.
    """
    chosen = list(rows)
    if only_method is not None:
        chosen = [r for r in chosen if r.method == only_method]
    if sample is not None:
        if sample < 0:
            raise ValueError("sample must not be negative")
        ranked = sorted(chosen, key=lambda r: hashlib.sha256(f"{seed}:{r.id}".encode()).digest())
        keep = {r.id for r in ranked[:sample]}
        chosen = [r for r in chosen if r.id in keep]
    return chosen


def evaluate(
    engine: Engine,
    store: ObjectStore,
    llm: LlmClient,
    tenant_id: UUID,
    *,
    stored: bool = False,
    use_fast: bool = True,
    only_method: str | None = None,
    sample: int | None = None,
    seed: int = 0,
) -> Report:
    with tenant_session(engine, tenant_id) as session:
        labelled = session.execute(
            text(
                "select l.inbound_message_id as id, l.new_value as truth, f.old_value as first_ai,"
                " l.source, m.subject, m.from_name, m.text_ref, a.mailbox_type, c.method,"
                " e.model as embedding_model from"
                " (select distinct on (inbound_message_id) inbound_message_id, new_value, source"
                "    from corrections where field = 'topic'"
                "    order by inbound_message_id, (source = 'human') desc, created_at desc) l"
                " join (select distinct on (inbound_message_id) inbound_message_id, old_value"
                "    from corrections where field = 'topic'"
                "    order by inbound_message_id, created_at asc) f using (inbound_message_id)"
                " join inbound_messages m on m.id = l.inbound_message_id and m.state = 'ready'"
                " join channel_accounts a on a.id = m.channel_account_id"
                " left join classifications c on c.inbound_message_id = l.inbound_message_id"
                " left join email_embeddings e on e.message_id = l.inbound_message_id"
                " order by m.received_at"
            )
        ).all()
        labelled = select_for_eval(labelled, only_method=only_method, sample=sample, seed=seed)
        sets = {
            kind: (ensure_topics(session, kind), descriptions(session, kind))
            for kind in {str(r.mailbox_type) for r in labelled}
        }
        tenant_name = str(session.execute(text("select name from tenants")).scalar_one())
        # Stored vectors only: the eval never embeds anything, so no mail text goes to an embedder.
        models: dict[str, FastModel | None] = {}
        vectors: dict[UUID, list[float] | None] = {}
        if use_fast and not stored:
            models = {kind: load_fast(session, kind) for kind in sets}
            vectors = {
                r.id: stored_vector(session, r.id)
                for r in labelled
                if models[str(r.mailbox_type)] is not None and r.embedding_model is not None
            }

    pairs: list[tuple[str, str]] = []
    timing = Report()
    routed: dict[str, list[int]] = {"auto": [0, 0], "to a person": [0, 0]}
    by_method: dict[str, list[int]] = {}
    by_source: dict[str, list[int]] = {}
    flagged = 0
    model_tag: str | None = None
    prompt_version: int | None = None
    for row in labelled:
        if stored:
            pairs.append((str(row.truth), str(row.first_ai)))
            counts = by_method.setdefault(str(row.method or "unknown"), [0, 0])
            counts[0] += 1
            counts[1] += str(row.truth) == str(row.first_ai)
            tally = by_source.setdefault(str(getattr(row, "source", "human")), [0, 0])
            tally[0] += 1
            tally[1] += str(row.truth) == str(row.first_ai)
            continue
        body = ""
        if row.text_ref:
            body = str(json.loads(store.get(row.text_ref)).get("reply", ""))
        started = time.monotonic()
        topics, described = sets[str(row.mailbox_type)]
        model = models.get(str(row.mailbox_type))
        vector = vectors.get(row.id)
        if model is None or vector is None or model.embedding_model != row.embedding_model:
            model, vector = None, None  # not comparable: rules and the LLM decide
        try:
            decision = decide(
                row.subject,
                body,
                topics,
                tenant_name,
                llm,
                described=described,
                mailbox_type=str(row.mailbox_type),
                fast=model,
                vector=vector,
                known_names=known_names_from(row.from_name),
            )
        except LlmUnavailable:
            # ADR-0020: a model that is down gives no decision; the report counts "no answer".
            pairs.append((str(row.truth), NO_ANSWER))
            continue
        timing.seconds += time.monotonic() - started
        timing.calls += 1
        answered = decision.method != "rule" or not decision.flags
        flagged += decision.needs_person
        if model_tag is None and decision.model is not None:
            model_tag, prompt_version = decision.model, decision.prompt_version
        predicted = decision.topic if answered else NO_ANSWER
        pairs.append((str(row.truth), predicted))
        group = routed["to a person" if decision.needs_person else "auto"]
        group[0] += 1
        group[1] += predicted == str(row.truth)
        counts = by_method.setdefault(decision.method, [0, 0])
        counts[0] += 1
        counts[1] += predicted == str(row.truth)
        tally = by_source.setdefault(str(getattr(row, "source", "human")), [0, 0])
        tally[0] += 1
        tally[1] += predicted == str(row.truth)
    report = score(pairs)
    report.by_method = by_method
    report.by_source = by_source
    report.partial = only_method is not None or sample is not None
    report.model, report.prompt_version = model_tag, prompt_version
    report.seconds, report.calls, report.needs_person = timing.seconds, timing.calls, flagged
    report.routed = {name: counts for name, counts in routed.items() if counts[0]}
    return report


def _counts(pairs: dict[str, list[int]]) -> dict[str, dict[str, int]]:
    return {name: {"total": c[0], "correct": c[1]} for name, c in pairs.items()}


def run_row(report: Report, tenant_id: UUID) -> dict[str, Any]:
    """The counts-only row saved in `eval_runs`: topic names and numbers, never mail text."""
    topics: dict[str, list[int]] = {}
    for (truth, predicted), count in report.confusion.items():
        if truth == NO_ANSWER:
            continue
        entry = topics.setdefault(truth, [0, 0])
        entry[0] += count
        entry[1] += count if truth == predicted else 0
    wrong = sorted(
        ((pair, n) for pair, n in report.confusion.items() if pair[0] != pair[1]),
        key=lambda item: (-item[1], item[0]),
    )[:10]
    row: dict[str, Any] = {
        "tenant_id": tenant_id,
        "labelled": report.labelled,
        "accuracy": report.accuracy,
        "model": report.model,
        "prompt_version": report.prompt_version,
        "flagged": report.needs_person,
        "avg_seconds": report.average_seconds if report.calls else None,
        "by_method": _counts(report.by_method),
        "per_topic": _counts(topics),
        "confusion": [{"label": t, "predicted": p, "count": n} for (t, p), n in wrong],
    }
    for source, prefix in SOURCE_COLUMNS:
        total, right = report.by_source.get(source, [0, 0])
        row[f"{prefix}_total"], row[f"{prefix}_correct"] = total, right
    return row


def _params(row: dict[str, Any], source: str, created_at: datetime | None) -> dict[str, Any]:
    params = dict(row)
    for key in ("by_method", "per_topic", "confusion"):
        params[key] = json.dumps(row[key])
    return {**params, "source": source, "created_at": created_at}


def save_run(session: Session, report: Report, tenant_id: UUID) -> int:
    """Save one full run and return its id. Callers never save a partial run."""
    params = _params(run_row(report, tenant_id), "live", None)
    statement = text(
        """
            insert into eval_runs (tenant_id, labelled, accuracy, model, prompt_version,
              human_correct,
              human_total, synthetic_correct, synthetic_total, held_out_correct, held_out_total,
              flagged, avg_seconds, by_method, per_topic, confusion, source, created_at)
            values (:tenant_id, :labelled, :accuracy, :model, :prompt_version, :human_correct,
              :human_total, :synthetic_correct, :synthetic_total, :held_out_correct,
              :held_out_total, :flagged, :avg_seconds, cast(:by_method as jsonb),
              cast(:per_topic as jsonb), cast(:confusion as jsonb), :source,
              coalesce(:created_at, now()))
            returning id
        """
    )
    return int(session.execute(statement, params).scalar_one())


def save_backfill_run(session: Session, row: dict[str, Any], created_at: datetime) -> bool:
    """Add an earlier run once; False when a backfill row for that time already exists."""
    statement = text(
        """
            insert into eval_runs (tenant_id, labelled, accuracy, model, prompt_version,
              human_correct,
              human_total, synthetic_correct, synthetic_total, held_out_correct, held_out_total,
              flagged, avg_seconds, by_method, per_topic, confusion, source, created_at)
            values (:tenant_id, :labelled, :accuracy, :model, :prompt_version, :human_correct,
              :human_total, :synthetic_correct, :synthetic_total, :held_out_correct,
              :held_out_total, :flagged, :avg_seconds, cast(:by_method as jsonb),
              cast(:per_topic as jsonb), cast(:confusion as jsonb), :source,
              coalesce(:created_at, now()))
            on conflict (tenant_id, created_at) where source = 'backfill' do nothing
            returning id
        """
    )
    return session.execute(statement, _params(row, "backfill", created_at)).first() is not None


def format_report(report: Report) -> str:
    """Plain text: counts and topic names only."""
    lines = ["partial run: only some labelled messages were scored", ""] if report.partial else []
    lines += [
        f"labelled messages: {report.labelled}",
        f"correct: {report.correct} ({report.accuracy:.0%})",
        f"no answer (model down, invalid or suspected injection): {report.no_answer}",
        f"flagged for a person: {report.needs_person}",
        f"average seconds per message: {report.average_seconds:.1f}",
        "",
    ]
    for name, (total, right) in report.routed.items():
        lines.append(f"{name}: {total} messages, {right} correct ({right / total:.0%})")
    for source, label in SOURCE_LINES:
        total, right = report.by_source.get(source, [0, 0])
        if total or source == "human":
            lines.append(f"{label}: {total}, {right} correct ({right / total if total else 0:.0%})")
    ordered = ["rule", "ml", "llm"]
    methods = [m for m in ordered if m in report.by_method]
    methods += [m for m in report.by_method if m not in ordered]
    shown = [m for m in methods if report.by_method[m][0]]
    for method in shown:
        total, right = report.by_method[method]
        lines.append(f"{method}: {total} messages, {right} correct ({right / total:.0%})")
    if "ml" in shown:
        lines.append("note: ml accuracy is optimistic (the model saw these messages)")
    lines += ["", "confusion (label -> predicted): count"]
    for (truth, predicted), count in sorted(report.confusion.items(), key=lambda i: (-i[1], i[0])):
        mark = "  " if truth == predicted else "! "
        lines.append(f"{mark}{truth} -> {predicted}: {count}")
    return "\n".join(lines)
