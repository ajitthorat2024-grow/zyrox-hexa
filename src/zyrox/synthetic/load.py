"""Put the invented labels into `corrections` (ADR-0019), through a tenant session.

Each classified, ready message gets a topic row and an intent row: old value is the AI's own
answer, new value is the label. Rows carry no person (`user_id` is null) and `source` says which
split they belong to. The AI's classification is never changed. The report holds counts only.
"""

from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.orm import Session

from zyrox.synthetic.labels import Label

REASON = "Synthetic label"
SOURCES = {"train": "synthetic", "eval": "synthetic_eval"}
CHUNK = 200


@dataclass
class LoadReport:
    loaded: int = 0
    not_yet_classified: int = 0
    spam: int = 0
    unknown: int = 0


def _find(
    session: Session, message_ids: list[str]
) -> dict[str, tuple[object, str | None, str | None]]:
    found: dict[str, tuple[object, str | None, str | None]] = {}
    for start in range(0, len(message_ids), CHUNK):
        rows = session.execute(
            text(
                "select m.rfc822_message_id as mid, m.id, c.topic, c.intent"
                " from inbound_messages m"
                " left join classifications c on c.inbound_message_id = m.id"
                " where m.rfc822_message_id = any(:ids) and m.state = 'ready'"
            ),
            {"ids": message_ids[start : start + CHUNK]},
        ).all()
        for r in rows:
            found[str(r.mid)] = (r.id, r.topic, r.intent)
    return found


def load_labels(session: Session, labels: list[Label]) -> LoadReport:
    report = LoadReport()
    support = [lb for lb in labels if lb.kind != "spam"]
    report.spam = len(labels) - len(support)
    found = _find(session, [lb.message_id for lb in support])
    done = {
        (r.mid, str(r.field))
        for r in session.execute(
            text(
                "select inbound_message_id as mid, field from corrections"
                " where source in ('human', 'synthetic', 'synthetic_eval')"
            )
        ).all()
    }
    for lb in support:
        hit = found.get(lb.message_id)
        if hit is None:
            report.unknown += 1
            continue
        message, topic, intent = hit
        if topic is None or intent is None:
            report.not_yet_classified += 1
            continue
        wrote = False
        for name, old, new in (("topic", topic, lb.topic), ("intent", intent, lb.intent)):
            if new is None or (message, name) in done:
                continue
            session.execute(
                text(
                    "insert into corrections (tenant_id, inbound_message_id, user_id, field,"
                    " old_value, new_value, reason, source) values"
                    " (nullif(current_setting('app.tenant_id', true), '')::uuid, :m, null, :f,"
                    " :o, :n, :r, :s)"
                ),
                {"m": message, "f": name, "o": old, "n": new, "r": REASON, "s": SOURCES[lb.split]},
            )
            wrote = True
        report.loaded += wrote
    return report
