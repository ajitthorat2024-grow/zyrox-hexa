"""The blank-line test after an address line must stay linear on long runs of spaces/tabs."""

import time

import pytest

from zyrox.guardrails.pii_names import _is_blank_from, _next_line

RUN = " \t" * 100_000


@pytest.mark.parametrize(
    ("text", "blank"),
    [
        ("", True),
        ("   ", True),
        (" \t\n", True),
        ("\t\r\n", True),
        (" x", False),
        ("\tword", False),
    ],
)
def test_blank_from_matches_the_old_rule(text: str, blank: bool) -> None:
    assert _is_blank_from(text, 0) is blank


def test_long_whitespace_run_is_fast_and_gives_same_answer() -> None:
    blank_text = "line\n" + RUN + "\n"
    filled_text = "line\n" + RUN + "x"
    start = time.perf_counter()
    assert _next_line(blank_text, 4) is None
    assert _next_line(filled_text, 4) == 5
    assert _next_line("line\n" + RUN, 4) is None
    assert time.perf_counter() - start < 1.0
