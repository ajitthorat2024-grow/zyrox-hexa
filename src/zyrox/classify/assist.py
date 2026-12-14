"""The `assist` job (ADR-0016): for mail that needs the owner, in a personal mailbox only.

It stores a 2-line summary, a one-line "why it matters", a due date if the email states one, and a
suggested reply. The reply is a DRAFT in `assistant_notes`: this module never sends anything and
does not touch the send gate (`zyrox.effects.dispatch`). The rows cascade with the message, so the
90-day retention purge removes them with the mail. No mail text goes to the log or the audit event:
ids, a model name and a yes/no only.
"""

import json
import logging
from collections.abc import Sequence
from datetime import UTC, date, datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field
from sqlalchemy import Engine, text

from zyrox.classify.known_names import known_names_from
from zyrox.classify.service import KIND, MAX_TEXT_CHARS
from zyrox.common.audit import record_system_event
from zyrox.common.db import tenant_session
from zyrox.common.storage import ObjectStore
from zyrox.guardrails import INJECTION_THRESHOLD, injection_score
from zyrox.llm import LlmClient, LlmOutputInvalid, LlmUnavailable, fence, load
from zyrox.observability import CallStat, timed_json, trace_calls
from zyrox.queue import Handler, Job, PermanentError

log = logging.getLogger("zyrox.assist")


class AssistAnswer(BaseModel):
    summary: str = Field(max_length=400)
    why_it_matters: str = Field(max_length=200)
    due_date: date | None = None
    draft_reply: str = Field(max_length=1500)


def write_notes(
    subject: str,
    body: str,
    llm: LlmClient,
    today: date,
    stats: list[CallStat] | None = None,
    *,
    known_names: Sequence[str] = (),
) -> AssistAnswer | None:
    """The notes for one email, or None when it must not (or cannot) be done."""
    content = f"{subject}\n{body}"[:MAX_TEXT_CHARS]
    if injection_score(content) >= INJECTION_THRESHOLD:
        return None
    data = {
        "mailbox_kind": KIND["personal"],
        "today": today.isoformat(),
        "email": fence(content),  # the client masks it once, with the known names (ADR-0024)
    }
    return timed_json(llm, stats, "assist", data, AssistAnswer, known_names=known_names)[0]


def make_handler(engine: Engine, store: ObjectStore, llm: LlmClient) -> Handler:
    def handle(_session: object, job: Job) -> None:
        message_id = UUID(str(job.payload["message_id"]))
        with tenant_session(engine, job.tenant_id) as session:
            row = session.execute(
                text(
                    "select m.subject, m.from_name, m.text_ref, a.mailbox_type, c.action_level,"
                    " n.id as done from inbound_messages m"
                    " join channel_accounts a on a.id = m.channel_account_id"
                    " join classifications c on c.inbound_message_id = m.id"
                    " left join assistant_notes n on n.inbound_message_id = m.id"
                    " where m.id = :i"
                ),
                {"i": message_id},
            ).one_or_none()
        if row is None:
            raise PermanentError("the message is gone or not classified")
        if row.mailbox_type != "personal" or row.action_level != "action_needed":
            return  # only personal mail that needs the owner
        if row.done is not None:
            return  # already written: running twice changes nothing
        body = ""
        if row.text_ref:
            body = str(json.loads(store.get(row.text_ref)).get("reply", ""))
        stats: list[CallStat] = []
        try:
            answer = write_notes(
                row.subject,
                body,
                llm,
                datetime.now(UTC).date(),
                stats,
                known_names=known_names_from(row.from_name),
            )
            trace_calls(job.tenant_id, "personal", llm.model, None, stats)
        except LlmOutputInvalid:
            trace_calls(job.tenant_id, "personal", llm.model, None, stats)
            log.info("assist skipped id=%s reason=invalid_output", message_id)
            return
        except LlmUnavailable:
            trace_calls(job.tenant_id, "personal", llm.model, None, stats)
            if llm.backend.name == "fake" or job.attempts >= job.max_attempts:
                log.info("assist skipped id=%s reason=no_model", message_id)
                return
            raise
        if answer is None:
            log.info("assist skipped id=%s reason=injection_suspected", message_id)
            return
        with tenant_session(engine, job.tenant_id) as session:
            stored: Any = session.execute(
                text(
                    "insert into assistant_notes (tenant_id, inbound_message_id, summary,"
                    " why_it_matters, due_date, draft_reply, model, prompt_version)"
                    " values (:t, :m, :s, :w, :d, :r, :model, :pv)"
                    " on conflict (inbound_message_id) do nothing returning id"
                ),
                {
                    "t": job.tenant_id,
                    "m": message_id,
                    "s": answer.summary,
                    "w": answer.why_it_matters,
                    "d": answer.due_date,
                    "r": answer.draft_reply,
                    "model": llm.model,
                    "pv": load("assist").version,
                },
            ).scalar_one_or_none()
            if stored is not None:
                record_system_event(
                    session,
                    job.tenant_id,
                    "message.assisted",
                    "ok",
                    "inbound_message",
                    str(message_id),
                    {"has_due_date": answer.due_date is not None, "sent": False},
                )
        log.info("assist saved id=%s draft_only=true", message_id)

    return handle
