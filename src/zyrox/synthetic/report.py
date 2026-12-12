"""A per-mail report of the invented mail: the answer key next to what the pipeline did (ADR-0019).

Local development only. Joins the generator's labels with the Demo Retail tenant's stored
classifications by Message-ID. The mail text is invented, but the caller still prints only counts
and file paths. The joining and formatting here need no database; `fetch_pipeline` reads one.
"""

import csv
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.orm import Session

from zyrox.synthetic.emails import SyntheticEmail
from zyrox.synthetic.labels import Label

NOT_INGESTED = "not ingested yet"
TIERS = {"rule": "rules", "ml": "fast", "llm": "LLM"}
SPLITS = {"train": "train", "eval": "held-out"}
CHUNK = 200
COLUMNS = (
    "key",
    "message_id",
    "subject",
    "label_kind",
    "label_split",
    "label_topic",
    "label_intent",
    "label_action_level",
    "label_reason",
    "status",
    "pipeline_topic",
    "pipeline_intent",
    "pipeline_action_level",
    "pipeline_tier",
    "pipeline_confidence",
    "pipeline_reason",
    "topic_ok",
    "intent_ok",
    "action_ok",
    "in_spam",
    "human_correction",
)
# What each intent means, in plain words. The generator holds no rationale text of its own.
INTENT_MEANING = {
    "REFUND_STATUS": "customer asks where a refund already requested is",
    "REFUND_REQUEST": "customer asks for money back",
    "ORDER_STATUS": "customer asks where an order is",
    "CANCEL_ORDER": "customer asks to cancel an order",
    "ADDRESS_CHANGE": "customer asks to change the delivery address",
    "DELIVERY_ISSUE": "customer reports a late, lost or damaged delivery",
    "INVOICE_REQUEST": "customer asks for an invoice or bill copy",
    "PAYMENT_ISSUE": "customer reports a payment problem",
    "COMPLAINT": "customer complains about service or product",
    "SALES_ENQUIRY": "customer asks about buying or prices",
    "GENERAL_QUESTION": "customer asks a general question that needs no action",
    "OTHER": "customer writes about something outside the main topics",
}


@dataclass(frozen=True)
class Pipeline:
    state: str
    topic: str | None = None
    intent: str | None = None
    action_level: str | None = None
    method: str | None = None
    confidence: str | None = None
    reason: str | None = None


def label_reason(label: Label) -> str:
    """One plain line: why the answer key says what it says."""
    if label.kind == "spam":
        return "spam: invented promotion or prize mail, expected to land in Spam"
    meaning = INTENT_MEANING.get(label.intent or "", "customer message")
    topic = (label.topic or "").lower()
    return f"{(label.intent or 'unknown').lower().replace('_', ' ')}: {meaning} ({topic} topic)"


def _flag(expected: str | None, got: str | None) -> str:
    return "" if expected is None or got is None else str(expected == got).lower()


def _correction_text(changes: list[tuple[str, str, str]]) -> str:
    return "; ".join(f"{f}: {old} -> {new}" for f, old, new in changes)


def build_rows(
    emails: Iterable[SyntheticEmail],
    labels: Iterable[Label],
    pipeline: dict[str, Pipeline],
    corrections: dict[str, list[tuple[str, str, str]]],
) -> list[dict[str, str]]:
    by_key = {e.key: e for e in emails}
    rows: list[dict[str, str]] = []
    for lb in labels:
        p = pipeline.get(lb.message_id)
        spam_kind = lb.kind == "spam"
        row = dict.fromkeys(COLUMNS, "")
        row.update(
            key=lb.key,
            message_id=lb.message_id,
            subject=by_key[lb.key].subject if lb.key in by_key else "",
            label_kind=lb.kind,
            label_split="spam" if spam_kind else SPLITS.get(lb.split, lb.split),
            label_topic=lb.topic or "",
            label_intent=lb.intent or "",
            label_action_level=lb.action_level or "",
            label_reason=label_reason(lb),
        )
        if p is None:
            row["status"] = NOT_INGESTED
        else:
            classified = p.topic is not None
            row["in_spam"] = str(p.state == "spam").lower()
            row["status"] = (
                "classified"
                if classified
                else "spam"
                if p.state == "spam"
                else f"ingested, not classified ({p.state})"
            )
            if classified:
                row.update(
                    pipeline_topic=p.topic or "",
                    pipeline_intent=p.intent or "",
                    pipeline_action_level=p.action_level or "",
                    pipeline_tier=TIERS.get(p.method or "", p.method or ""),
                    pipeline_confidence=p.confidence or "",
                    pipeline_reason=p.reason or "",
                    topic_ok=_flag(lb.topic, p.topic),
                    intent_ok=_flag(lb.intent, p.intent),
                    action_ok=_flag(lb.action_level, p.action_level),
                )
        row["human_correction"] = _correction_text(corrections.get(lb.message_id, []))
        rows.append(row)
    return rows


def write_csv(path: Path, rows: list[dict[str, str]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=COLUMNS)
        writer.writeheader()
        writer.writerows(rows)


def _pct(part: int, whole: int) -> str:
    return f"{100 * part / whole:.1f}%" if whole else "-"


def _is_miss(row: dict[str, str]) -> bool:
    if row["label_kind"] == "spam":
        return row["status"] != NOT_INGESTED and row["in_spam"] != "true"
    if row["in_spam"] == "true":
        return True
    return "false" in (row["topic_ok"], row["intent_ok"], row["action_ok"])


def _pair(row: dict[str, str]) -> str:
    if row["label_kind"] == "spam":
        return "Spam -> " + (row["pipeline_topic"] or "not spam")
    if row["in_spam"] == "true":
        return f"{row['label_topic']} -> Spam"
    got = row["pipeline_topic"]
    if got == row["label_topic"]:
        return f"{got} -> {got} (intent or action level only)"
    return f"{row['label_topic']} -> {got}"


def render_markdown(rows: list[dict[str, str]]) -> str:
    out = ["# Synthetic label report", ""]
    status = Counter(r["status"] for r in rows)
    out += [f"{len(rows)} mails.", "", "## Status", "", "| Status | Mails |", "| --- | --- |"]
    out += [f"| {s} | {n} |" for s, n in sorted(status.items())]
    topics = Counter((r["label_topic"] or "(spam)") for r in rows)
    out += ["", "## Mails per topic (answer key)", "", "| Topic | Mails |", "| --- | --- |"]
    out += [f"| {t} | {n} |" for t, n in sorted(topics.items())]
    classified = [r for r in rows if r["status"] == "classified" and r["label_kind"] != "spam"]
    tiers: dict[str, list[dict[str, str]]] = defaultdict(list)
    for r in classified:
        tiers[r["pipeline_tier"]].append(r)
    out += [
        "",
        "## Accuracy per tier (classified support mail)",
        "",
        "| Tier | Mails | Topic | Intent | Action level |",
        "| --- | --- | --- | --- | --- |",
    ]
    for tier, items in sorted(tiers.items()):
        n = len(items)
        cells = [_pct(sum(r[f] == "true" for r in items), n) for f in ("topic_ok", "intent_ok")]
        cells.append(_pct(sum(r["action_ok"] == "true" for r in items), n))
        out.append(f"| {tier} | {n} | " + " | ".join(cells) + " |")
    spam_rows = [r for r in rows if r["label_kind"] == "spam" and r["status"] != NOT_INGESTED]
    caught = sum(r["in_spam"] == "true" for r in spam_rows)
    out += ["", f"Spam caught: {caught} of {len(spam_rows)} ingested spam mails.", ""]
    groups: dict[str, list[dict[str, str]]] = defaultdict(list)
    for r in rows:
        if _is_miss(r):
            groups[_pair(r)].append(r)
    out += ["## Mismatches by topic pair (expected -> pipeline)", ""]
    if not groups:
        out.append("None.")
    for pair, items in sorted(groups.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        out += [f"### {pair} ({len(items)})", ""]
        for r in items:
            out.append(
                f"- {r['key']}: intent {r['label_intent'] or '-'} -> {r['pipeline_intent'] or '-'},"
                f" tier {r['pipeline_tier'] or '-'}, confidence {r['pipeline_confidence'] or '-'}"
            )
        out.append("")
    return "\n".join(out) + "\n"


def write_markdown(path: Path, rows: list[dict[str, str]]) -> None:
    path.write_text(render_markdown(rows), encoding="utf-8", newline="\n")


def fetch_pipeline(
    session: Session, message_ids: list[str]
) -> tuple[dict[str, Pipeline], dict[str, list[tuple[str, str, str]]]]:
    """What the pipeline stored for these Message-IDs, and any human corrections."""
    found: dict[str, Pipeline] = {}
    ids: dict[str, str] = {}
    for start in range(0, len(message_ids), CHUNK):
        rows = session.execute(
            text(
                "select m.id, m.rfc822_message_id as mid, m.state, c.topic, c.intent,"
                " c.action_level, c.method, c.confidence, c.reason"
                " from inbound_messages m"
                " left join classifications c on c.inbound_message_id = m.id"
                " where m.rfc822_message_id = any(:ids)"
            ),
            {"ids": message_ids[start : start + CHUNK]},
        ).all()
        for r in rows:
            mid = str(r.mid)
            ids[str(r.id)] = mid
            found[mid] = Pipeline(
                state=str(r.state),
                topic=r.topic,
                intent=r.intent,
                action_level=r.action_level,
                method=r.method,
                confidence=None if r.confidence is None else str(r.confidence),
                reason=r.reason,
            )
    fixes: dict[str, list[tuple[str, str, str]]] = defaultdict(list)
    for r in session.execute(
        text(
            "select inbound_message_id as m, field, old_value, new_value from corrections"
            " where source = 'human' order by created_at"
        )
    ).all():
        owner_mid = ids.get(str(r.m))
        if owner_mid:
            fixes[owner_mid].append((str(r.field), str(r.old_value), str(r.new_value)))
    return found, dict(fixes)
