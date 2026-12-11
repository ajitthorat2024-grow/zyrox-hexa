"""SYN1d: the report with no labels at all keeps working (pins current behaviour)."""

import re

from zyrox.classify.evaluation import Report, format_report


def test_a_report_with_no_labels_in_any_source_prints_without_error_and_with_zeros() -> None:
    text = format_report(Report())
    assert "labelled messages: 0" in text
    assert "correct: 0" in text
    for line in text.splitlines():
        if line.startswith(("human labels", "synthetic")):
            assert re.search(r"\b0, 0 correct \(0%\)|: 0\b", line), line


def test_a_report_with_empty_per_source_entries_does_not_divide_by_zero() -> None:
    report = Report(by_source={"human": [0, 0], "synthetic": [0, 0], "synthetic_eval": [0, 0]})
    assert "labelled messages: 0" in format_report(report)
