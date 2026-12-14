"""The `classify` job (ADR-0013, ADR-0016): rules first, then the model, with guardrails G3 and G4.

The mailbox type (company or personal), set by a person, picks the topics and intents. For the
model tier the email is classified once at temperature 0. Only a borderline answer (action needed,
"Personal/needs reply", Other, or a JSON retry) gets two more samples at temperature 0.7; those need
all three to agree, or it goes to a person with the flag `low_agreement`. The model's own confidence
is not asked for and plays no part in routing.

Mail that cannot be classified safely is not dropped: it is stored as topic `Other` with
`needs_person` set and a short reason, so a person looks at it. That covers: no model configured,
an invalid model answer, answers that disagree, and a message that looks like it is trying to
instruct the model. A model that cannot be reached is different (ADR-0020): nothing is stored; the
job retries with back-off and then once an hour until the model answers. Nothing here sends mail,
and no mail text is logged or put in the audit event: ids, topic names, method and numbers only.
"""

import json
import logging
import time
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any, Literal, cast
from uuid import UUID

from pydantic import BaseModel, Field, create_model
from sqlalchemy import Engine, text

from zyrox.classify import entities as ent
from zyrox.classify import rules
from zyrox.classify.fast import FastModel, ensure_vector
from zyrox.classify.fast import load as load_fast
from zyrox.classify.known_names import known_names_from
from zyrox.classify.topics import (
    ACTION_LEVELS,
    OTHER,
    PERSONAL_INTENTS,
    descriptions,
    ensure_topics,
    intents_for,
)
from zyrox.common.audit import record_system_event
from zyrox.common.db import tenant_session
from zyrox.common.storage import ObjectStore
from zyrox.guardrails import INJECTION_THRESHOLD, injection_score
from zyrox.guardrails.redact import redact
from zyrox.llm import Embedder, LlmClient, LlmOutputInvalid, LlmUnavailable, fence, load
from zyrox.observability import CallStat, timed_json, trace_calls
from zyrox.queue import Handler, Job, PermanentError, enqueue
from zyrox.queue.jobs import DeferredError

log = logging.getLogger("zyrox.classify")

PARK_DELAY = timedelta(hours=1)  # how long mail waits between tries while the model is down

MAX_TEXT_CHARS = 4000
AGREEMENT_RUNS = 3
SAMPLE_TEMPERATURE = 0.7
FIRST_TEMPERATURE = 0.0
# After the first (temperature 0) answer, these are the cases worth two more samples.
BORDERLINE_TOPICS = frozenset({"Personal/needs reply", OTHER})
RULE_CONFIDENCE = 0.9
RULE_REASON = "Matched a known phrase"
Method = Literal["rule", "ml", "llm"]
KIND = {
    "company": "a company's customer-support inbox. The writers are its customers.",
    "personal": "a person's own inbox. The reader is the owner, not a support team.",
}


@dataclass
class Decision:
    topic: str
    intent: str
    confidence: float
    method: Method
    reason: str
    entities: list[ent.Entity] = field(default_factory=list)
    needs_person: bool = False
    flags: list[str] = field(default_factory=list)
    model: str | None = None
    prompt_version: int | None = None
    action_level: str | None = None
    agreement: int | None = None
    runs: int | None = None


def borderline(answer: Any, retried: bool) -> bool:
    """Is the single temperature-0 answer one that deserves a second opinion?"""
    return retried or answer.action_level == "action_needed" or answer.topic in BORDERLINE_TOPICS


def _needs_person(flag: str, reason: str, found: list[ent.Entity]) -> Decision:
    return Decision(OTHER, "OTHER", 0.0, "rule", reason, found, True, [flag])


def topic_lines(topics: list[str], described: dict[str, str]) -> str:
    """One line per topic, with what it means, so the model can tell them apart."""
    return "\n".join(f"- {t}: {described[t]}" if described.get(t) else f"- {t}" for t in topics)


def intent_lines(mailbox_type: str) -> str:
    if mailbox_type == "personal":
        return "\n".join(f"- {name}: {meaning}" for name, meaning in PERSONAL_INTENTS)
    return ", ".join(intents_for(mailbox_type))


def answer_model(topics: list[str], intents: tuple[str, ...] | None = None) -> type[BaseModel]:
    """The schema the model must fill: only this mailbox's topics and intents (G4)."""
    literal: Any = Literal  # a Literal built from runtime values
    allowed: tuple[str, ...] = intents or intents_for("company")
    return create_model(
        "ClassifyAnswer",
        action_level=(literal[ACTION_LEVELS], ...),
        topic=(literal[tuple(topics)], ...),
        intent=(literal[allowed], ...),
        order_id=(str | None, None),
        reason=(str, Field(max_length=200)),
    )


def decide(
    subject: str,
    body: str,
    topics: list[str],
    tenant_name: str,
    llm: LlmClient,
    *,
    final_attempt: bool = False,  # kept for callers; no longer changes anything (ADR-0020)
    described: dict[str, str] | None = None,
    mailbox_type: str = "company",
    stats: list[CallStat] | None = None,
    fast: FastModel | None = None,
    vector: list[float] | None = None,
    known_names: Sequence[str] = (),  # sender and customer names, hidden anywhere in the text
) -> Decision:
    content = f"{subject}\n{body}"[:MAX_TEXT_CHARS]
    company = mailbox_type == "company"
    found = ent.extract(content) if company else []
    if injection_score(content) >= INJECTION_THRESHOLD:
        return _needs_person(
            "prompt_injection_suspected", "The email looks like it is giving the AI orders", found
        )
    hit = rules.match(content, topics) if company else None
    if hit is not None:
        return Decision(
            hit.topic,
            hit.intent,
            RULE_CONFIDENCE,
            "rule",
            RULE_REASON,
            found,
            action_level=hit.action_level,
        )

    if fast is not None and vector is not None:
        answer = fast.predict(vector)
        if answer is not None and answer[0] in topics:
            topic, probability = answer
            entry = fast.profile[topic]
            return Decision(
                topic,
                entry["intent"],
                probability,
                "ml",
                "Fast model",
                found,
                False,
                [],
                "fast-ml",
                None,
                entry.get("action_level"),
                1,
                1,
            )

    schema = answer_model(topics, intents_for(mailbox_type))
    data = {
        "tenant_name": tenant_name,
        "mailbox_kind": KIND[mailbox_type],
        "topics": topic_lines(topics, described or {}),
        "intents": intent_lines(mailbox_type),
        "email": fence(content),  # the client masks it once, with the known names (ADR-0024)
    }
    answers: list[Any] = []
    try:
        first, info = timed_json(
            llm,
            stats,
            "classify",
            data,
            schema,
            temperature=FIRST_TEMPERATURE,
            known_names=known_names,
        )
        answers.append(cast(Any, first))
        if borderline(first, info.attempts > 1):
            for _ in range(AGREEMENT_RUNS - 1):
                answers.append(
                    cast(
                        Any,
                        timed_json(
                            llm,
                            stats,
                            "classify",
                            data,
                            schema,
                            temperature=SAMPLE_TEMPERATURE,
                            known_names=known_names,
                        )[0],
                    )
                )
    except LlmOutputInvalid:
        return _needs_person("model_output_invalid", "The AI gave no usable answer", found)
    except LlmUnavailable:
        if llm.backend.name == "fake":
            return _needs_person("no_model", "No AI model is switched on", found)
        raise  # ADR-0020: an unreachable model never produces a stored decision

    votes = Counter((a.action_level, a.topic, a.intent) for a in answers)
    (level, topic, intent), agreement = votes.most_common(1)[0]
    chosen = next(
        a for a in answers if (a.action_level, a.topic, a.intent) == (level, topic, intent)
    )
    if company:
        order = ent.order_id_if_real(chosen.order_id, content)
        if order is not None and order not in found:
            found.insert(0, order)
    runs = len(answers)
    unsure = agreement < runs
    return Decision(
        topic,
        intent,
        round(agreement / runs, 3),
        "llm",
        "The AI's answers did not agree" if unsure else str(chosen.reason),
        found,
        unsure,
        ["low_agreement"] if unsure else [],
        llm.model,
        load("classify").version,
        level,
        agreement,
        runs,
    )


def make_handler(
    engine: Engine, store: ObjectStore, llm: LlmClient, *, embedder: Embedder | None = None
) -> Handler:
    def handle(_session: object, job: Job) -> None:
        message_id = UUID(str(job.payload["message_id"]))
        with tenant_session(engine, job.tenant_id) as session:
            row = session.execute(
                text(
                    "select m.state, m.subject, m.text_ref, m.from_name, c.id as done,"
                    " a.mailbox_type"
                    " from inbound_messages m"
                    " join channel_accounts a on a.id = m.channel_account_id"
                    " left join classifications c on c.inbound_message_id = m.id where m.id = :i"
                ),
                {"i": message_id},
            ).one_or_none()
            if row is None:
                raise PermanentError("the message no longer exists")
            if row.state != "ready" or row.done is not None:
                return  # not ready, or already classified: running twice changes nothing
            mailbox_type = str(row.mailbox_type)
            topics = ensure_topics(session, mailbox_type)
            described = descriptions(session, mailbox_type)
            tenant_name = str(session.execute(text("select name from tenants")).scalar_one())
            fast = load_fast(session, mailbox_type) if embedder is not None else None
        body = ""
        if row.text_ref:
            body = str(json.loads(store.get(row.text_ref)).get("reply", ""))

        names = known_names_from(row.from_name)
        started = time.perf_counter()
        vector = (
            ensure_vector(
                engine,
                embedder,
                job.tenant_id,
                message_id,
                redact(row.subject + " " + body, known_names=names).text,
            )
            if embedder is not None
            else None
        )
        if fast is not None and fast.embedding_model != str(getattr(embedder, "model", "")):
            fast = None  # built from another embedding model: its vectors are not comparable

        stats: list[CallStat] = []
        try:
            decision = decide(
                row.subject,
                body,
                topics,
                tenant_name,
                llm,
                described=described,
                mailbox_type=mailbox_type,
                stats=stats,
                fast=fast,
                vector=vector,
                known_names=names,
            )
        except LlmUnavailable as error:
            trace_calls(job.tenant_id, mailbox_type, llm.model, None, stats)
            if job.attempts >= job.max_attempts:
                # Last normal attempt: wait an hour and try again, never store Other (ADR-0020).
                raise DeferredError(PARK_DELAY) from error
            raise
        except Exception:
            trace_calls(job.tenant_id, mailbox_type, llm.model, None, stats)
            raise
        if decision.method == "ml":
            took = round((time.perf_counter() - started) * 1000)
            stats.append(CallStat("fast-ml", 0, took, 0, 0, "ok", None, 0))
            trace_calls(job.tenant_id, mailbox_type, "fast-ml", None, stats)
        else:
            trace_calls(job.tenant_id, mailbox_type, llm.model, decision.agreement, stats)

        with tenant_session(engine, job.tenant_id) as session:
            stored = session.execute(
                text(
                    "insert into classifications (tenant_id, inbound_message_id, topic, intent,"
                    " entities, confidence, method, needs_person, reason, flags, model,"
                    " prompt_version, action_level, agreement, runs) values (:t, :m, :topic,"
                    " :intent,"
                    " cast(:ents as jsonb), :conf, :method, :np, :reason, cast(:flags as jsonb),"
                    " :model, :pv, :level, :agree, :runs)"
                    " on conflict (inbound_message_id) do nothing returning id"
                ),
                {
                    "t": job.tenant_id,
                    "m": message_id,
                    "topic": decision.topic,
                    "intent": decision.intent,
                    "ents": json.dumps(
                        [{"type": e.type, "value": e.value} for e in decision.entities]
                    ),
                    "conf": decision.confidence,
                    "method": decision.method,
                    "np": decision.needs_person,
                    "reason": redact(decision.reason).text[:200],
                    "flags": json.dumps(decision.flags),
                    "model": decision.model,
                    "pv": decision.prompt_version,
                    "level": decision.action_level,
                    "agree": decision.agreement,
                    "runs": decision.runs,
                },
            ).scalar_one_or_none()
            if (
                stored is not None
                and mailbox_type == "personal"
                and decision.action_level == ("action_needed")
            ):
                # Summary and a draft reply, written by a separate job (never sent; ADR-0016).
                enqueue(
                    session, "assist", {"message_id": str(message_id)}, dedupe_key=str(message_id)
                )
            if (
                stored is not None
                and session.execute(
                    text("select 1 from customer_sources where status = 'active' limit 1")
                ).scalar_one_or_none()
                is not None
            ):
                # Which customer record this is, by a separate job (ADR-0023).
                enqueue(
                    session,
                    "customer_link",
                    {"message_id": str(message_id)},
                    dedupe_key=str(message_id),
                )
            if stored is not None:
                record_system_event(
                    session,
                    job.tenant_id,
                    "message.classified",
                    "needs_person" if decision.needs_person else "ok",
                    "inbound_message",
                    str(message_id),
                    {
                        "topic": decision.topic,
                        "intent": decision.intent,
                        "action_level": decision.action_level,
                        "method": decision.method,
                        "agreement": decision.agreement,
                        "runs": decision.runs,
                        "flags": decision.flags,
                    },
                )
        log.info(
            "classified id=%s method=%s topic=%s level=%s agreement=%s/%s needs_person=%s",
            message_id,
            decision.method,
            decision.topic,
            decision.action_level,
            decision.agreement,
            decision.runs,
            decision.needs_person,
        )

    return handle
