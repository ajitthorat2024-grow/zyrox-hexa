"""CLS-FIX-c: choosing which labelled messages a (partial) eval run scores. No DB, no model.

Assumed interface (src/zyrox/classify/evaluation.py):
  select_for_eval(rows, *, only_method: str | None = None, sample: int | None = None,
                  seed: int = 0) -> list
  `rows` are objects with `.id` (UUID) and `.method` (stored method or None). `only_method` keeps
  rows whose stored method equals it; `sample` then takes that many at random, deterministic for a
  seed, independent of the order the rows arrive in; both None returns every row unchanged.
  Report has a bool field `partial` (default False), and format_report says "partial run" when set.
"""

import contextlib
from types import SimpleNamespace
from uuid import UUID

import pytest

from zyrox.classify.evaluation import Report, format_report, select_for_eval


def row(n: int, method: str | None) -> SimpleNamespace:
    return SimpleNamespace(id=UUID(int=n), method=method)


def pool(count: int = 40) -> list[SimpleNamespace]:
    methods = ["rule", "ml", "llm", "llm", None]
    return [row(i, methods[i % len(methods)]) for i in range(1, count + 1)]


def ids(rows: list[SimpleNamespace]) -> list[UUID]:
    return [r.id for r in rows]


def test_with_no_options_every_row_is_kept_in_order() -> None:
    rows = pool()
    assert select_for_eval(rows) == rows


def test_only_method_llm_keeps_only_llm_rows() -> None:
    chosen = select_for_eval(pool(), only_method="llm")
    assert chosen
    assert {r.method for r in chosen} == {"llm"}
    assert len(chosen) == sum(1 for r in pool() if r.method == "llm")


@pytest.mark.parametrize("method", ["rule", "ml"])
def test_only_method_selects_the_other_tiers_too(method: str) -> None:
    assert {r.method for r in select_for_eval(pool(), only_method=method)} == {method}


def test_rows_with_no_stored_method_are_skipped_by_only_method() -> None:
    assert all(r.method is not None for r in select_for_eval(pool(), only_method="llm"))


def test_a_method_nobody_has_gives_an_empty_selection() -> None:
    assert select_for_eval(pool(), only_method="other") == []


def test_sample_takes_exactly_n_distinct_rows_from_the_pool() -> None:
    chosen = select_for_eval(pool(), sample=7, seed=1)
    assert len(chosen) == 7
    assert len(set(ids(chosen))) == 7
    assert set(ids(chosen)) <= set(ids(pool()))


def test_the_same_seed_gives_the_same_sample_every_time() -> None:
    first = ids(select_for_eval(pool(), sample=10, seed=42))
    assert ids(select_for_eval(pool(), sample=10, seed=42)) == first
    assert ids(select_for_eval(pool(), sample=10, seed=42)) == first


def test_the_sample_does_not_depend_on_the_order_rows_arrive_in() -> None:
    rows = pool()
    forward = set(ids(select_for_eval(rows, sample=10, seed=5)))
    backward = set(ids(select_for_eval(list(reversed(rows)), sample=10, seed=5)))
    assert forward == backward


def test_different_seeds_give_different_samples() -> None:
    samples = {tuple(sorted(ids(select_for_eval(pool(200), sample=10, seed=s)))) for s in range(5)}
    assert len(samples) > 1


def test_a_sample_larger_than_the_pool_returns_every_row() -> None:
    assert sorted(ids(select_for_eval(pool(5), sample=50, seed=1))) == sorted(ids(pool(5)))


def test_a_sample_of_zero_is_empty_or_rejected() -> None:
    with contextlib.suppress(ValueError):
        assert select_for_eval(pool(), sample=0, seed=1) == []


def test_only_method_and_sample_combine_by_sampling_inside_the_method() -> None:
    chosen = select_for_eval(pool(100), only_method="llm", sample=5, seed=3)
    assert len(chosen) == 5
    assert {r.method for r in chosen} == {"llm"}
    assert ids(chosen) == ids(select_for_eval(pool(100), only_method="llm", sample=5, seed=3))


def test_selection_does_not_change_the_input_list() -> None:
    rows = pool()
    snapshot = list(rows)
    select_for_eval(rows, only_method="llm", sample=3, seed=9)
    assert rows == snapshot


def test_a_partial_report_says_partial_run_and_a_full_one_does_not() -> None:
    assert Report().partial is False
    full = format_report(Report(labelled=2, correct=1))
    partial = format_report(Report(labelled=2, correct=1, partial=True))
    assert "partial run" not in full.lower()
    assert "partial run" in partial.lower()
