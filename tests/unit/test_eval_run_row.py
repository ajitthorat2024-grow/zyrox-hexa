"""EVAL-HIST-a: `run_row` turns a Report into the counts-only row saved in `eval_runs`.

Spec: .claude/reports/eval-hist-plan.md (Interfaces). Pure logic: no database. Topic names and
numbers only; never mail text. Keys of the returned dict are the `eval_runs` column names.
"""

import json
from collections import Counter
from typing import Any
from uuid import uuid4

from zyrox.classify.evaluation import NO_ANSWER, Report, run_row

TENANT = uuid4()


def as_json(value: Any) -> Any:
    return json.loads(value) if isinstance(value, str) else value


def report(**changes: Any) -> Report:
    base: dict[str, Any] = {
        "labelled": 25,
        "correct": 15,
        "needs_person": 4,
        "seconds": 30.0,
        "calls": 10,
        "confusion": Counter(
            {
                ("Orders", "Orders"): 10,
                ("Orders", "Sales"): 1,
                ("Billing", "Billing"): 5,
                ("Billing", "Complaints"): 3,
                ("Delivery", "Complaints"): 4,
                ("Orders", NO_ANSWER): 2,
            }
        ),
        "by_source": {"human": [5, 4], "synthetic": [12, 8], "synthetic_eval": [8, 3]},
        "by_method": {"rule": [10, 10], "llm": [15, 5]},
        "model": "qwen3:4b-instruct",
        "prompt_version": 5,
    }
    base.update(changes)
    return Report(**base)


def test_the_row_carries_model_prompt_version_flagged_and_average_seconds() -> None:
    row = run_row(report(), TENANT)
    assert row["model"] == "qwen3:4b-instruct"
    assert row["prompt_version"] == 5
    assert row["flagged"] == 4
    assert row["avg_seconds"] == 3.0
    assert row["labelled"] == 25


def test_a_stored_run_has_no_model_and_no_prompt_version() -> None:
    row = run_row(report(model=None, prompt_version=None), TENANT)
    assert row["model"] is None
    assert row["prompt_version"] is None


def test_source_names_map_to_human_synthetic_and_held_out() -> None:
    row = run_row(report(), TENANT)
    assert (row["human_correct"], row["human_total"]) == (4, 5)
    assert (row["synthetic_correct"], row["synthetic_total"]) == (8, 12)
    assert (row["held_out_correct"], row["held_out_total"]) == (3, 8)


def test_a_source_missing_from_the_run_is_zero_of_zero() -> None:
    row = run_row(report(by_source={"synthetic_eval": [8, 3]}), TENANT)
    assert (row["human_correct"], row["human_total"]) == (0, 0)
    assert (row["synthetic_correct"], row["synthetic_total"]) == (0, 0)
    assert (row["held_out_correct"], row["held_out_total"]) == (3, 8)


def test_a_source_never_leaks_into_another_column() -> None:
    row = run_row(report(by_source={"synthetic": [12, 8]}), TENANT)
    assert row["held_out_total"] == 0
    assert row["human_total"] == 0


def test_per_topic_counts_are_the_diagonal_over_every_pair_with_that_label() -> None:
    topics = as_json(run_row(report(), TENANT)["per_topic"])
    assert topics["Orders"] == {"total": 13, "correct": 10}
    assert topics["Billing"] == {"total": 8, "correct": 5}
    assert topics["Delivery"] == {"total": 4, "correct": 0}


def test_no_answer_is_never_a_topic() -> None:
    topics = as_json(run_row(report(), TENANT)["per_topic"])
    assert NO_ANSWER not in topics


def test_per_topic_totals_add_up_to_the_labelled_count() -> None:
    topics = as_json(run_row(report(), TENANT)["per_topic"])
    assert sum(t["total"] for t in topics.values()) == 25
    assert sum(t["correct"] for t in topics.values()) == 15


def test_by_method_holds_total_and_correct() -> None:
    methods = as_json(run_row(report(), TENANT)["by_method"])
    assert methods["rule"] == {"total": 10, "correct": 10}
    assert methods["llm"] == {"total": 15, "correct": 5}


def test_confusion_lists_wrong_pairs_only_most_frequent_first() -> None:
    pairs = as_json(run_row(report(), TENANT)["confusion"])
    assert all(p["label"] != p["predicted"] for p in pairs)
    counts = [p["count"] for p in pairs]
    assert counts == sorted(counts, reverse=True)
    assert pairs[0] == {"label": "Delivery", "predicted": "Complaints", "count": 4}
    assert {"label": "Billing", "predicted": "Billing", "count": 5} not in pairs


def test_confusion_keeps_at_most_ten_pairs_and_the_biggest_ones() -> None:
    wrong = Counter({(f"T{i:02d}", "Other"): i for i in range(1, 16)})
    pairs = as_json(run_row(report(confusion=wrong), TENANT)["confusion"])
    assert len(pairs) == 10
    assert [p["count"] for p in pairs] == list(range(15, 5, -1))


def test_equal_counts_are_ordered_by_label_then_predicted() -> None:
    tied = Counter({("B", "X"): 2, ("A", "Y"): 2, ("A", "X"): 2})
    pairs = as_json(run_row(report(confusion=tied), TENANT)["confusion"])
    assert [(p["label"], p["predicted"]) for p in pairs] == [("A", "X"), ("A", "Y"), ("B", "X")]


def test_a_run_with_no_mistakes_has_an_empty_confusion_list() -> None:
    perfect = Counter({("Orders", "Orders"): 3})
    assert as_json(run_row(report(confusion=perfect), TENANT)["confusion"]) == []


def test_the_row_holds_counts_and_names_only_no_mail_text() -> None:
    row = run_row(report(), TENANT)
    allowed = {"Orders", "Sales", "Billing", "Complaints", "Delivery", "rule", "llm"}
    strings: set[str] = set()

    def walk(value: Any) -> None:
        if isinstance(value, dict):
            for k, v in value.items():
                strings.add(str(k))
                walk(v)
        elif isinstance(value, list):
            for v in value:
                walk(v)
        elif isinstance(value, str):
            strings.add(value)

    for key in ("by_method", "per_topic", "confusion"):
        walk(as_json(row[key]))
    assert strings - {"total", "correct", "label", "predicted", "count", NO_ANSWER} <= allowed
