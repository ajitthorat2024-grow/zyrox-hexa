"""The golden set and the faithfulness runner (CLAUDE.md: replies state only retrieved facts)."""

import importlib.util
from collections import Counter

import pytest

from tests.ai.faithfulness import Fact, GoldenCase, claims, failures, load_golden, unsupported

CASES = load_golden()


def test_golden_set_has_twenty_unique_questions() -> None:
    assert len(CASES) == 20
    assert len({c.id for c in CASES}) == 20
    assert len({c.question for c in CASES}) == 20


def test_golden_set_covers_answers_and_handoffs() -> None:
    kinds = Counter(c.expected_handoff for c in CASES)
    assert kinds[False] >= 15, "most questions should have a sourced answer"
    assert kinds[True] >= 3, "keep cases where the right move is to hand over to a person"


@pytest.mark.parametrize("case", CASES, ids=lambda c: c.id)
def test_expected_answer_is_faithful_to_its_own_facts(case: GoldenCase) -> None:
    assert unsupported(case.expected_answer, case.facts) == set()


@pytest.mark.parametrize("case", [c for c in CASES if c.expected_handoff], ids=lambda c: c.id)
def test_a_handoff_has_no_facts_and_states_no_claims(case: GoldenCase) -> None:
    assert case.facts == []
    assert claims(case.expected_answer) == set()


def test_runner_catches_an_invented_fact() -> None:
    facts = [Fact(source="Returns policy", text="Items can be returned within 10 days.")]
    assert unsupported("Items can be returned within 10 days.", facts) == set()
    assert unsupported("Items can be returned within 30 days.", facts) == {"30"}
    assert unsupported("Refunds take 3 days. Order AR-99 shipped.", facts) == {"3", "AR-99"}
    assert unsupported("It shipped on Monday in March.", facts) == {"monday", "march"}


def test_runner_catches_an_invented_fact_in_every_golden_answer() -> None:
    def invents(question: str, facts: list[Fact]) -> str:
        return next(c.expected_answer for c in CASES if c.question == question) + " It costs ₹7777."

    assert set(failures(invents, CASES)) == {c.id for c in CASES}


def test_runner_passes_a_writer_that_repeats_the_expected_answers() -> None:
    def repeats(question: str, facts: list[Fact]) -> str:
        return next(c.expected_answer for c in CASES if c.question == question)

    assert failures(repeats, CASES) == {}


@pytest.mark.skipif(
    importlib.util.find_spec("zyrox.replies") is None,
    reason="waiting for the reply pipeline (M5): zyrox.replies.compose_reply does not exist yet",
)
def test_real_reply_pipeline_states_only_sourced_facts() -> None:
    from zyrox.replies import compose_reply  # type: ignore[import-not-found]

    assert failures(compose_reply, CASES) == {}
