"""SYN1c: the `import-gmail` subcommand, the scope kept inside scripts/, and the runbook.

Assumed: `scripts.seed_synthetic._import_gmail` calls `scripts.synthetic_gmail.run_import(**kwargs)`
(looked up on the module at call time) with keyword `address` and `limit`, `dry_run`, and returns
its exit code.
"""

import re
from pathlib import Path
from typing import Any

import pytest

from scripts import seed_synthetic, synthetic_gmail
from tests.unit.test_no_real_mail_or_send_paths import ADDRESS, SAFE_DOMAIN, SEND_CALLS, tracked

ROOT = Path(__file__).resolve().parents[2]
FAKE_ADDRESS = "demo.inbox" + "@" + "mail-one.test"
SCRIPT = ROOT / "scripts" / "synthetic_gmail.py"


class Spy:
    def __init__(self, code: int = 0) -> None:
        self.calls: list[dict[str, Any]] = []
        self.code = code

    def __call__(self, **kwargs: Any) -> int:
        self.calls.append(kwargs)
        return self.code


@pytest.fixture
def spy(monkeypatch: pytest.MonkeyPatch) -> Spy:
    s = Spy()
    monkeypatch.setattr(synthetic_gmail, "run_import", s)
    monkeypatch.delenv("SYNTHETIC_GMAIL_ADDRESS", raising=False)
    return s


# --- the subcommand ---


@pytest.mark.parametrize("environment", ["production", "staging", "prod", "ci"])
def test_import_gmail_refuses_outside_local_before_anything_else(
    environment: str, spy: Spy, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("ENVIRONMENT", environment)
    code = seed_synthetic.main(["import-gmail", "--address", FAKE_ADDRESS])
    assert code != 0
    assert spy.calls == []
    assert "local" in capsys.readouterr().err.lower()


def test_import_gmail_passes_the_address_and_options_through(
    spy: Spy, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ENVIRONMENT", "local")
    code = seed_synthetic.main(
        ["import-gmail", "--address", FAKE_ADDRESS, "--limit", "100", "--dry-run"]
    )
    assert code == 0
    assert spy.calls[0]["address"] == FAKE_ADDRESS
    assert spy.calls[0]["limit"] == 100
    assert spy.calls[0]["dry_run"] is True


def test_the_address_can_come_from_the_environment(
    spy: Spy, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ENVIRONMENT", "local")
    monkeypatch.setenv("SYNTHETIC_GMAIL_ADDRESS", FAKE_ADDRESS)
    assert seed_synthetic.main(["import-gmail"]) == 0
    assert spy.calls[0]["address"] == FAKE_ADDRESS


def test_there_is_no_default_address(
    spy: Spy, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("ENVIRONMENT", "local")
    with pytest.raises(SystemExit) as stop:
        seed_synthetic.main(["import-gmail"])
    assert stop.value.code == 2
    assert spy.calls == []


def test_the_exit_code_of_the_import_is_returned(spy: Spy, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ENVIRONMENT", "local")
    spy.code = 2
    assert seed_synthetic.main(["import-gmail", "--address", FAKE_ADDRESS]) == 2


def test_the_limit_defaults_to_no_limit(spy: Spy, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ENVIRONMENT", "local")
    seed_synthetic.main(["import-gmail", "--address", FAKE_ADDRESS])
    assert spy.calls[0]["limit"] in (None, 0)
    assert spy.calls[0]["dry_run"] is False


# --- the scope stays in scripts/ ---


def test_gmail_insert_appears_only_under_scripts_never_in_src_or_apps() -> None:
    offenders = [
        p.relative_to(ROOT).as_posix()
        for folder in ("src", "apps")
        for p in (ROOT / folder).rglob("*")
        if p.is_file()
        and "node_modules" not in p.parts
        and ".next" not in p.parts
        and p.suffix in {".py", ".ts", ".tsx", ".js", ".json", ".toml", ".yaml", ".yml"}
        and "gmail.insert" in p.read_text(encoding="utf-8", errors="ignore")
    ]
    assert offenders == []


def test_the_script_asks_for_the_insert_scope() -> None:
    assert "gmail.insert" in SCRIPT.read_text(encoding="utf-8")


def test_the_runtime_connector_scope_is_still_read_only() -> None:
    from zyrox.connectors import gmail_api

    assert gmail_api.SCOPE.endswith("gmail.readonly")


def test_the_import_script_has_no_send_call_and_uses_no_other_gmail_method() -> None:
    source = SCRIPT.read_text(encoding="utf-8")
    assert not SEND_CALLS.search(source)
    assert "messages/import" in source
    for banned in ("/drafts", "/modify", "/trash", "batchDelete", "messages/insert", "/send"):
        assert banned not in source, banned
    assert not re.search(r"\.(delete|patch|put)\(", source)


def test_only_the_scripts_folder_names_the_import_module() -> None:
    offenders = [
        p.relative_to(ROOT).as_posix()
        for folder in ("src", "apps")
        for p in (ROOT / folder).rglob("*.py")
        if "synthetic_gmail" in p.read_text(encoding="utf-8", errors="ignore")
    ]
    assert offenders == []


def test_the_token_path_in_the_script_is_under_the_secrets_folder() -> None:
    source = SCRIPT.read_text(encoding="utf-8")
    assert ".secrets" in source or "secrets_dir" in source
    assert "synthetic-gmail-token" in source


# --- the runbook ---

RUNBOOK = ROOT / "runbooks" / "demo-retail-dataset.md"


def test_the_runbook_exists_and_names_every_step_in_order() -> None:
    text = RUNBOOK.read_text(encoding="utf-8")
    steps = [
        "customers",
        "generate",
        "seed_admin",
        "import-gmail",
        "Connectors",
        "load-labels",
        "classify_eval",
    ]
    at = [text.find(s) for s in steps]
    assert -1 not in at, dict(zip(steps, at, strict=True))
    assert at == sorted(at)


def test_the_runbook_holds_no_email_address_and_no_secret_value() -> None:
    text = RUNBOOK.read_text(encoding="utf-8")
    domains = [d.decode() for d in ADDRESS.findall(text.encode())]
    assert domains == [], "the runbook must hold no address, not even an example one"
    lowered = text.lower()
    for marker in (
        "client_secret=",
        "refresh_token=",
        "ya29.",
        "1//0",
        "postgresql://",
        "password=",
    ):
        assert marker not in lowered, marker
    assert not re.search(r"GOCSPX-\w+", text)
    assert not re.search(r"\d{6,}-\w+\.apps\.googleusercontent\.com", text)


def test_the_runbook_warns_that_deleting_the_progress_file_duplicates_mail() -> None:
    text = RUNBOOK.read_text(encoding="utf-8").lower()
    assert "imported.json" in text
    assert "duplicate" in text


def test_the_runbook_mentions_the_trial_import_and_the_secrets_folder_by_path_only() -> None:
    text = RUNBOOK.read_text(encoding="utf-8")
    assert "--limit 100" in text
    assert ".secrets" in text


# --- no demo address in any tracked file ---


def test_no_tracked_file_holds_an_address_outside_the_reserved_domains_in_the_new_files() -> None:
    names = {
        "scripts/synthetic_gmail.py",
        "scripts/seed_synthetic.py",
        "runbooks/demo-retail-dataset.md",
    }
    bad: list[str] = []
    for path in tracked():
        rel = path.relative_to(ROOT).as_posix()
        if rel in names and path.is_file():
            for domain in ADDRESS.findall(path.read_bytes()):
                if not SAFE_DOMAIN.search(domain.decode().lower()):
                    bad.append(f"{rel}: {domain.decode()}")
    assert bad == []


def test_the_worker_log_files_are_ignored_by_git() -> None:
    lines = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    for name in ("worker.out.log", "worker.err.log"):
        assert name in lines, name
