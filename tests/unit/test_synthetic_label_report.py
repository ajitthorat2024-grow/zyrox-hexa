"""SYN-REPORT: joining the answer key with what the pipeline did. Invented data, no database."""

import csv
from pathlib import Path

from zyrox.synthetic.emails import generate
from zyrox.synthetic.labels import Label, labels_for
from zyrox.synthetic.report import (
    COLUMNS,
    NOT_INGESTED,
    Pipeline,
    build_rows,
    label_reason,
    render_markdown,
    write_csv,
    write_markdown,
)
from zyrox.synthetic.world import build_world

EMAILS = generate(build_world(), count=40)
LABELS = labels_for(EMAILS)
SUPPORT = [lb for lb in LABELS if lb.kind == "support"]
SPAM = [lb for lb in LABELS if lb.kind == "spam"]


def _right(lb: Label) -> Pipeline:
    return Pipeline("ready", lb.topic, lb.intent, lb.action_level, "ml", "0.910", "close match")


def test_not_ingested_when_nothing_stored() -> None:
    rows = build_rows(EMAILS, LABELS, {}, {})
    assert len(rows) == 40
    assert {r["status"] for r in rows} == {NOT_INGESTED}
    assert all(set(r) == set(COLUMNS) for r in rows)


def test_flags_and_tier_for_a_correct_and_a_wrong_answer() -> None:
    good, bad = SUPPORT[0], SUPPORT[1]
    wrong = Pipeline("ready", "Zzz", good.intent, "info_only", "llm", "0.5", "model said so")
    pipe = {good.message_id: _right(good), bad.message_id: wrong}
    rows = {r["key"]: r for r in build_rows(EMAILS, LABELS, pipe, {})}
    assert rows[good.key]["topic_ok"] == "true"
    assert rows[good.key]["pipeline_tier"] == "fast"
    assert rows[good.key]["pipeline_reason"] == "close match"
    assert rows[bad.key]["topic_ok"] == "false"
    assert rows[bad.key]["pipeline_tier"] == "LLM"
    assert rows[bad.key]["label_split"] in {"train", "held-out"}


def test_spam_state_and_human_correction() -> None:
    spam, other = SPAM[0], SUPPORT[0]
    pipe = {spam.message_id: Pipeline("spam"), other.message_id: Pipeline("spam")}
    fixes = {other.message_id: [("topic", "A", "B"), ("intent", "X", "Y")]}
    rows = {r["key"]: r for r in build_rows(EMAILS, LABELS, pipe, fixes)}
    assert rows[spam.key]["in_spam"] == "true"
    assert rows[spam.key]["label_split"] == "spam"
    assert rows[other.key]["human_correction"] == "topic: A -> B; intent: X -> Y"


def test_label_reason_is_plain_text() -> None:
    assert "expected to land in Spam" in label_reason(SPAM[0])
    assert SUPPORT[0].intent and SUPPORT[0].intent.split("_")[0].lower() in label_reason(SUPPORT[0])


def test_files_have_one_row_per_mail_and_group_mismatches(tmp_path: Path) -> None:
    pipe = {lb.message_id: _right(lb) for lb in SUPPORT}
    bad = SUPPORT[0]
    pipe[bad.message_id] = Pipeline("ready", "Zzz", bad.intent, bad.action_level, "rule", "0.9", "")
    rows = build_rows(EMAILS, LABELS, pipe, {})
    write_csv(tmp_path / "r.csv", rows)
    write_markdown(tmp_path / "r.md", rows)
    with (tmp_path / "r.csv").open(encoding="utf-8", newline="") as f:
        assert len(list(csv.DictReader(f))) == 40
    md = render_markdown(rows)
    assert f"{bad.topic} -> Zzz (1)" in md
    assert "Accuracy per tier" in md
    assert (tmp_path / "r.md").read_text(encoding="utf-8") == md
