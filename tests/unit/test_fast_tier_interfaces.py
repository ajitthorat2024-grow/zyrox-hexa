"""The fast ML tier shape (M4.4a): module, report, JSON model, migration, script, dependency.

No database. These fail until the coder adds `zyrox.classify.fast` and migration 0018.
"""

import dataclasses
import inspect
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_the_fast_module_has_the_planned_interfaces() -> None:
    from zyrox.classify import fast

    assert callable(fast.embed_message) and callable(fast.train)
    assert list(inspect.signature(fast.embed_message).parameters) == [
        "session",
        "embedder",
        "tenant_id",
        "message_id",
        "text",
    ]
    assert list(inspect.signature(fast.train).parameters)[:3] == [
        "engine",
        "tenant_id",
        "mailbox_type",
    ]
    assert isinstance(fast.MAX_TEXT_CHARS, int) and fast.MAX_TEXT_CHARS > 0


def test_the_train_report_holds_names_and_counts_only() -> None:
    from zyrox.classify.fast import TrainReport

    fields = {f.name for f in dataclasses.fields(TrainReport)}
    assert fields == {
        "labelled",
        "topics",
        "accuracy",
        "threshold",
        "active",
        "reason",
        "version",
    }


def test_the_model_is_never_pickled() -> None:
    source = (ROOT / "src" / "zyrox" / "classify" / "fast.py").read_text(encoding="utf-8")
    for banned in ("pickle", "joblib", "marshal", "dill"):
        assert not re.search(rf"\b{banned}\b", source), banned


def test_the_migration_stores_json_not_a_blob() -> None:
    files = list((ROOT / "migrations" / "versions").glob("0018_fast_tier*.py"))
    assert len(files) == 1
    sql = files[0].read_text(encoding="utf-8").lower()
    assert "email_embeddings" in sql and "fast_models" in sql
    assert "vector(1024)" in sql
    assert "on delete cascade" in sql
    assert "model jsonb" in sql and "bytea" not in sql
    assert "row level security" in sql and "tenant_isolation" in sql
    assert re.search(r"down_revision.*['\"]0017['\"]", sql)


def test_scikit_learn_is_a_declared_dependency() -> None:
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8").lower()
    assert "scikit-learn" in pyproject
    assert "scikit-learn" in (ROOT / "uv.lock").read_text(encoding="utf-8").lower()


def test_the_training_script_takes_a_tenant_and_a_mailbox_type() -> None:
    script = ROOT / "scripts" / "train_fast_tier.py"
    assert script.exists()
    source = script.read_text(encoding="utf-8")
    assert "--tenant" in source and "--mailbox" in source
    assert "company" in source and "personal" in source
