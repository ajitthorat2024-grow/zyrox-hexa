"""RED-AUDIT PR c follow-up: the one place that turns a `from_name` into `known_names`.

Interface the coder must match:
`zyrox.classify.known_names.known_names_from(from_name: str | None) -> list[str]`
- None, "" and whitespace-only give []
- anything else gives a one-element list holding the stripped name
It is used by the classify handler, the assist handler and the eval path.
"""

import pytest

from zyrox.classify.known_names import known_names_from


@pytest.mark.parametrize("empty", [None, "", " ", "   ", "\t", "\n", " \t\r\n "])
def test_no_sender_name_means_no_known_names(empty: str | None) -> None:
    assert known_names_from(empty) == []


def test_a_name_comes_back_as_a_one_element_list() -> None:
    assert known_names_from("Leela Menon") == ["Leela Menon"]


def test_the_name_is_stripped() -> None:
    assert known_names_from("  Leela Menon \t") == ["Leela Menon"]


def test_inner_spaces_and_devanagari_are_kept() -> None:
    assert known_names_from(" Asha  Verma ") == ["Asha  Verma"]
    assert known_names_from("लीला मेनन") == ["लीला मेनन"]


def test_each_call_returns_a_new_list() -> None:
    first = known_names_from("Leela Menon")
    first.append("x")
    assert known_names_from("Leela Menon") == ["Leela Menon"]
    assert known_names_from(None) is not known_names_from(None)
