"""CLS-FIX-c: partial eval runs (`--only-method`, `--sample/--seed`) on the real database.

Assumed interface: `evaluate(..., only_method: str | None = None, sample: int | None = None,
seed: int = 0)` returns a Report with `partial=True` when either option is given (False for a full
run); `scripts.classify_eval` takes `--only-method`, `--sample`, `--seed`, passes them to evaluate
and writes the headline `eval_runs` row only for a full run; else prints a "partial run" line.
The model is a fake; no network.
"""

from collections.abc import Callable
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import Engine, text

from tests.integration.test_classify import (
    Admin,
    admin,  # noqa: F401 (fixture)
    api_uses_the_test_bucket,  # noqa: F401 (autouse fixture)
)
from tests.integration.test_fast_retrain_eval import Llm, labelled, live
from zyrox.classify.evaluation import Report, evaluate
from zyrox.common.storage import ObjectStore


def seed_mixed(owner: Engine, a: Admin) -> None:
    labelled(owner, a, method="llm")
    labelled(owner, a, method="llm")
    labelled(owner, a, method="llm")
    labelled(owner, a, method="rule")
    labelled(owner, a, method="ml")
    labelled(owner, a, method=None)


def test_only_method_llm_asks_the_model_only_for_mail_stored_as_llm(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    admin: Admin,  # noqa: F811
) -> None:
    seed_mixed(owner_engine, admin)
    llm = Llm()
    report = live(app_engine, store, admin, llm, use_fast=False, only_method="llm")
    assert report.labelled == 3
    assert llm.asked == 3
    assert report.partial is True


def test_only_method_llm_in_stored_mode_counts_only_llm_rows(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    admin: Admin,  # noqa: F811
) -> None:
    seed_mixed(owner_engine, admin)
    report = live(app_engine, store, admin, Llm(), stored=True, only_method="llm")
    assert report.by_method == {"llm": [3, 3]}
    assert report.labelled == 3


def test_a_full_run_is_unchanged_and_not_partial(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    admin: Admin,  # noqa: F811
) -> None:
    seed_mixed(owner_engine, admin)
    report = live(app_engine, store, admin, Llm(), stored=True)
    assert report.labelled == 6
    assert report.partial is False


def distinct_labels(owner: Engine, a: Admin, count: int) -> None:
    for i in range(count):
        labelled(owner, a, truth=f"Topic{i}", first_ai=f"Topic{i}", method="llm")


def test_sample_scores_exactly_n_labelled_mail(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    admin: Admin,  # noqa: F811
) -> None:
    distinct_labels(owner_engine, admin, 10)
    llm = Llm()
    report = live(app_engine, store, admin, llm, use_fast=False, sample=4, seed=1)
    assert report.labelled == 4
    assert llm.asked == 4
    assert report.partial is True


def test_the_same_seed_scores_the_same_mail_and_another_seed_can_differ(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    admin: Admin,  # noqa: F811
) -> None:
    distinct_labels(owner_engine, admin, 30)

    def picked(seed: int) -> frozenset[tuple[str, str]]:
        report = live(app_engine, store, admin, Llm(), stored=True, sample=5, seed=seed)
        return frozenset(report.confusion)

    assert picked(7) == picked(7)
    assert len({picked(s) for s in range(1, 6)}) > 1


def test_a_sample_bigger_than_the_labelled_set_scores_everything(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    admin: Admin,  # noqa: F811
) -> None:
    distinct_labels(owner_engine, admin, 3)
    report = live(app_engine, store, admin, Llm(), stored=True, sample=100, seed=1)
    assert report.labelled == 3


def test_only_method_and_sample_together_sample_inside_the_method(
    app_engine: Engine,
    owner_engine: Engine,
    store: ObjectStore,
    admin: Admin,  # noqa: F811
) -> None:
    seed_mixed(owner_engine, admin)
    report = live(app_engine, store, admin, Llm(), stored=True, only_method="llm", sample=2, seed=1)
    assert report.by_method == {"llm": [2, 2]}


# ---- the command ------------------------------------------------------------------------------


def eval_runs(owner: Engine, tenant: UUID) -> int:
    with owner.connect() as c:
        return int(
            c.execute(
                text("select count(*) from eval_runs where tenant_id = :t"), {"t": tenant}
            ).scalar_one()
        )


class Tool:
    def __init__(self, main: Callable[[list[str]], int], name: str) -> None:
        self.main = main
        self.tenant_name = name
        self.seen: dict[str, Any] = {}


@pytest.fixture
def tool(
    monkeypatch: pytest.MonkeyPatch,
    owner_engine: Engine,
    admin: Admin,  # noqa: F811
) -> Tool:
    import scripts.classify_eval as module
    from tests.integration.reclassify_helpers import rename_tenant

    made = Tool(module.main, rename_tenant(owner_engine, admin[0].tenant_id))

    def fake_evaluate(*args: Any, **kwargs: Any) -> Report:
        made.seen.update(kwargs)
        partial = kwargs.get("only_method") is not None or kwargs.get("sample") is not None
        return Report(labelled=3, correct=2, partial=partial)

    monkeypatch.setattr(module, "evaluate", fake_evaluate)
    return made


def test_a_full_command_run_still_writes_the_headline_number(
    owner_engine: Engine,
    admin: Admin,  # noqa: F811
    tool: Tool,
) -> None:
    assert tool.main(["--tenant", tool.tenant_name]) == 0
    assert eval_runs(owner_engine, admin[0].tenant_id) == 1


@pytest.mark.parametrize(
    "flags",
    [
        ["--only-method", "llm"],
        ["--sample", "5", "--seed", "3"],
        ["--only-method", "llm", "--sample", "5"],
    ],
)
def test_a_partial_command_run_does_not_write_the_headline_and_says_so(
    owner_engine: Engine,
    admin: Admin,  # noqa: F811
    tool: Tool,
    capsys: pytest.CaptureFixture[str],
    flags: list[str],
) -> None:
    assert tool.main(["--tenant", tool.tenant_name, *flags]) == 0
    assert "partial run" in capsys.readouterr().out.lower()
    assert eval_runs(owner_engine, admin[0].tenant_id) == 0


def test_the_command_passes_the_options_to_evaluate(admin: Admin, tool: Tool) -> None:  # noqa: F811
    flags = ["--only-method", "llm", "--sample", "5", "--seed", "9"]
    tool.main(["--tenant", tool.tenant_name, *flags])
    assert tool.seen["only_method"] == "llm"
    assert tool.seen["sample"] == 5
    assert tool.seen["seed"] == 9


def test_a_full_command_run_passes_no_selection(admin: Admin, tool: Tool) -> None:  # noqa: F811
    tool.main(["--tenant", tool.tenant_name])
    assert tool.seen.get("only_method") is None
    assert tool.seen.get("sample") is None


def test_an_unknown_method_is_rejected(admin: Admin, tool: Tool) -> None:  # noqa: F811
    with pytest.raises(SystemExit):
        tool.main(["--tenant", tool.tenant_name, "--only-method", "magic"])


def test_the_evaluate_function_is_importable_with_the_new_options() -> None:
    import inspect

    params = inspect.signature(evaluate).parameters
    assert {"only_method", "sample", "seed"} <= set(params)
