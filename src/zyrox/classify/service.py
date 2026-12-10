"""The `classify` job (ADR-0013): rules first, then the model, with guardrails G3 and G4.

Mail that cannot be classified safely is not dropped: it is stored as topic `Other` with
`needs_person` set and a short reason, so a person looks at it. That covers: no model configured,
the model unreachable after all retries, an invalid model answer, a low-confidence answer, and a
message that looks like it is trying to instruct the model. Nothing here sends mail, and no mail
text is logged or put in the audit event: ids, topic names, method and numbers only.
"""

import json
import logging
from dataclasses import dataclass, field
from typing import Any, Literal, cast
from uuid import UUID

from pydantic import BaseModel, Field, create_model
from sqlalchemy import Engine, text

from zyrox.classify import entities as ent
from zyrox.classify import rules
from zyrox.classify.topics import INTENTS, OTHER, descriptions, ensure_topics
from zyrox.common.audit import record_system_event
from zyrox.common.db import tenant_session
from zyrox.common.storage import ObjectStore
from zyrox.guardrails import INJECTION_THRESHOLD, injection_score, mask_pii
from zyrox.llm import LlmClient, LlmOutputInvalid, LlmUnavailable, fence, load
from zyrox.queue import Handler, Job, PermanentError

log = logging.getLogger("zyrox.classify")

MAX_TEXT_CHARS = 4000
MIN_LLM_CONFIDENCE = 0.6
RULE_CONFIDENCE = 0.9
Method = Literal["rule", "ml", "llm"]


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


def _needs_person(flag: str, reason: str, found: list[ent.Entity]) -> Decision:
    return Decision(OTHER, "OTHER", 0.0, "rule", reason, found, True, [flag])


def topic_lines(topics: list[str], described: dict[str, str]) -> str:
    """One line per topic, with what it means, so the model can tell them apart."""
    return "\n".join(f"- {t}: {described[t]}" if described.get(t) else f"- {t}" for t in topics)


def answer_model(topics: list[str]) -> type[BaseModel]:
    """The schema the model must fill: only this tenant's topics and the fixed intents (G4)."""
    literal: Any = Literal  # a Literal built from runtime values
    return create_model(
        "ClassifyAnswer",
        topic=(literal[tuple(topics)], ...),
        intent=(literal[INTENTS], ...),
        order_id=(str | None, None),
        confidence=(float, Field(ge=0, le=1)),
        reason=(str, Field(max_length=200)),
    )


def decide(
    subject: str,
    body: str,
    topics: list[str],
    tenant_name: str,
    llm: LlmClient,
    *,
    final_attempt: bool,
    described: dict[str, str] | None = None,
) -> Decision:
    content = f"{subject}\n{body}"[:MAX_TEXT_CHARS]
    found = ent.extract(content)
    if injection_score(content) >= INJECTION_THRESHOLD:
        return _needs_person(
            "prompt_injection_suspected", "The email looks like it is giving the AI orders", found
        )
    hit = rules.match(content, topics)
    if hit is not None:
        return Decision(
            hit.topic, hit.intent, RULE_CONFIDENCE, "rule", "Matched a known phrase", found
        )

    schema = answer_model(topics)
    try:
        answer = cast(
            Any,
            llm.complete_json(
                "classify",
                {
                    "tenant_name": tenant_name,
                    "topics": topic_lines(topics, described or {}),
                    "email": fence(mask_pii(content)),
                },
                schema,
            ),
        )
    except LlmOutputInvalid:
        return _needs_person("model_output_invalid", "The AI gave no usable answer", found)
    except LlmUnavailable:
        if llm.backend.name == "fake":
            return _needs_person("no_model", "No AI model is switched on", found)
        if final_attempt:
            return _needs_person("model_unavailable", "The AI model could not be reached", found)
        raise
    order = ent.order_id_if_real(answer.order_id, content)
    if order is not None and order not in found:
        found.insert(0, order)
    weak = answer.confidence < MIN_LLM_CONFIDENCE
    return Decision(
        answer.topic,
        answer.intent,
        round(float(answer.confidence), 3),
        "llm",
        str(answer.reason),
        found,
        weak,
        ["low_confidence"] if weak else [],
        llm.model,
        load("classify").version,
    )


def make_handler(engine: Engine, store: ObjectStore, llm: LlmClient) -> Handler:
    def handle(_session: object, job: Job) -> None:
        message_id = UUID(str(job.payload["message_id"]))
        with tenant_session(engine, job.tenant_id) as session:
            row = session.execute(
                text(
                    "select m.state, m.subject, m.text_ref, c.id as done from inbound_messages m"
                    " left join classifications c on c.inbound_message_id = m.id where m.id = :i"
                ),
                {"i": message_id},
            ).one_or_none()
            if row is None:
                raise PermanentError("the message no longer exists")
            if row.state != "ready" or row.done is not None:
                return  # not ready, or already classified: running twice changes nothing
            topics = ensure_topics(session)
            described = descriptions(session)
            tenant_name = str(session.execute(text("select name from tenants")).scalar_one())
        body = ""
        if row.text_ref:
            body = str(json.loads(store.get(row.text_ref)).get("reply", ""))

        decision = decide(
            row.subject,
            body,
            topics,
            tenant_name,
            llm,
            final_attempt=job.attempts >= job.max_attempts,
            described=described,
        )

        with tenant_session(engine, job.tenant_id) as session:
            stored = session.execute(
                text(
                    "insert into classifications (tenant_id, inbound_message_id, topic, intent,"
                    " entities, confidence, method, needs_person, reason, flags, model,"
                    " prompt_version) values (:t, :m, :topic, :intent, cast(:ents as jsonb),"
                    " :conf, :method, :np, :reason, cast(:flags as jsonb), :model, :pv)"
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
                    "reason": decision.reason[:200],
                    "flags": json.dumps(decision.flags),
                    "model": decision.model,
                    "pv": decision.prompt_version,
                },
            ).scalar_one_or_none()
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
                        "method": decision.method,
                        "confidence": decision.confidence,
                        "flags": decision.flags,
                    },
                )
        log.info(
            "classified id=%s method=%s topic=%s needs_person=%s",
            message_id,
            decision.method,
            decision.topic,
            decision.needs_person,
        )

    return handle
