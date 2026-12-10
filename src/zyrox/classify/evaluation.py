"""Score the classifier against labels people gave through the corrections API (ADR-0015).

A label is the newest topic correction (or confirmation) on a message. Scoring runs the classifier
again on those messages with the current prompt and model, so a prompt change can be judged before
anyone relies on it. `stored=True` instead scores what the AI said the first time, without calling
the model. The report holds topic names and counts only: no subject, sender or body leaves here.
"""

import json
import time
from collections import Counter
from dataclasses import dataclass, field
from uuid import UUID

from sqlalchemy import Engine, text

from zyrox.classify.service import decide
from zyrox.classify.topics import descriptions, ensure_topics
from zyrox.common.db import tenant_session
from zyrox.common.storage import ObjectStore
from zyrox.llm import LlmClient

NO_ANSWER = "(no answer)"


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


def evaluate(
    engine: Engine, store: ObjectStore, llm: LlmClient, tenant_id: UUID, *, stored: bool = False
) -> Report:
    with tenant_session(engine, tenant_id) as session:
        labelled = session.execute(
            text(
                "select l.inbound_message_id as id, l.new_value as truth, f.old_value as first_ai,"
                " m.subject, m.text_ref, a.mailbox_type from"
                " (select distinct on (inbound_message_id) inbound_message_id, new_value"
                "    from corrections where field = 'topic'"
                "    order by inbound_message_id, created_at desc) l"
                " join (select distinct on (inbound_message_id) inbound_message_id, old_value"
                "    from corrections where field = 'topic'"
                "    order by inbound_message_id, created_at asc) f using (inbound_message_id)"
                " join inbound_messages m on m.id = l.inbound_message_id and m.state = 'ready'"
                " join channel_accounts a on a.id = m.channel_account_id"
                " order by m.received_at"
            )
        ).all()
        sets = {
            kind: (ensure_topics(session, kind), descriptions(session, kind))
            for kind in {str(r.mailbox_type) for r in labelled}
        }
        tenant_name = str(session.execute(text("select name from tenants")).scalar_one())

    pairs: list[tuple[str, str]] = []
    timing = Report()
    routed: dict[str, list[int]] = {"auto": [0, 0], "to a person": [0, 0]}
    flagged = 0
    for row in labelled:
        if stored:
            pairs.append((str(row.truth), str(row.first_ai)))
            continue
        body = ""
        if row.text_ref:
            body = str(json.loads(store.get(row.text_ref)).get("reply", ""))
        started = time.monotonic()
        topics, described = sets[str(row.mailbox_type)]
        decision = decide(
            row.subject,
            body,
            topics,
            tenant_name,
            llm,
            final_attempt=True,
            described=described,
            mailbox_type=str(row.mailbox_type),
        )
        timing.seconds += time.monotonic() - started
        timing.calls += 1
        answered = decision.method != "rule" or not decision.flags
        flagged += decision.needs_person
        predicted = decision.topic if answered else NO_ANSWER
        pairs.append((str(row.truth), predicted))
        group = routed["to a person" if decision.needs_person else "auto"]
        group[0] += 1
        group[1] += predicted == str(row.truth)
    report = score(pairs)
    report.seconds, report.calls, report.needs_person = timing.seconds, timing.calls, flagged
    report.routed = {name: counts for name, counts in routed.items() if counts[0]}
    return report


def format_report(report: Report) -> str:
    """Plain text: counts and topic names only."""
    lines = [
        f"labelled messages: {report.labelled}",
        f"correct: {report.correct} ({report.accuracy:.0%})",
        f"no answer (model down, invalid or suspected injection): {report.no_answer}",
        f"flagged for a person: {report.needs_person}",
        f"average seconds per message: {report.average_seconds:.1f}",
        "",
    ]
    for name, (total, right) in report.routed.items():
        lines.append(f"{name}: {total} messages, {right} correct ({right / total:.0%})")
    lines += ["", "confusion (label -> predicted): count"]
    for (truth, predicted), count in sorted(report.confusion.items(), key=lambda i: (-i[1], i[0])):
        mark = "  " if truth == predicted else "! "
        lines.append(f"{mark}{truth} -> {predicted}: {count}")
    return "\n".join(lines)
