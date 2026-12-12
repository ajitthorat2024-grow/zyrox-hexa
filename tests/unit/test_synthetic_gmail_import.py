"""SYN1c: the one-off Gmail import of invented mail, tested against a fake Google (no network).

Assumed interface of `scripts/synthetic_gmail.py` (tests inject every outside thing):

    run_import(*, address, client_id, client_secret, http, consent, sleep, progress_path,
               token_path, emails, limit=None, dry_run=False) -> int      # exit code
    SCOPES: sequence of the OAuth scopes asked for
    http: httpx.Client; consent(auth_url) -> code | None (None = timed out); sleep(seconds)
"""

import base64
import email
import hashlib
import json
import logging
import re
import sys
from email import policy
from pathlib import Path
from typing import Any

import pytest

from scripts import synthetic_gmail
from tests.fakes.google_import import (
    ACCESS_TOKEN,
    CLIENT_ID,
    CLIENT_SECRET,
    DEMO_ADDRESS,
    OTHER_ADDRESS,
    REFRESH_TOKEN,
    FakeConsent,
    FakeGoogleImport,
    FakeSleeper,
    google_error,
)
from zyrox.synthetic.emails import SyntheticEmail, generate
from zyrox.synthetic.world import build_world

INSERT = "https://www.googleapis.com/auth/gmail.insert"


@pytest.fixture(scope="module")
def mails() -> list[SyntheticEmail]:
    return generate(build_world(), count=20)


class Rig:
    def __init__(self, tmp_path: Path, mails: list[SyntheticEmail]) -> None:
        self.google = FakeGoogleImport()
        self.consent = FakeConsent()
        self.sleeper = FakeSleeper()
        self.mails = mails
        self.progress = tmp_path / "local-mail" / "synthetic" / "imported.json"
        self.token = tmp_path / ".secrets" / "store" / "synthetic-gmail-token"
        self.root = tmp_path

    def run(self, **override: Any) -> int:
        args: dict[str, Any] = {
            "address": DEMO_ADDRESS,
            "client_id": CLIENT_ID,
            "client_secret": CLIENT_SECRET,
            "http": self.google.client,
            "consent": self.consent,
            "sleep": self.sleeper,
            "progress_path": self.progress,
            "token_path": self.token,
            "secrets_root": self.root / ".secrets",
            "emails": self.mails,
        }
        args.update(override)
        return int(synthetic_gmail.run_import(**args))


@pytest.fixture
def rig(tmp_path: Path, mails: list[SyntheticEmail]) -> Rig:
    return Rig(tmp_path, mails)


def heard(capsys: pytest.CaptureFixture[str], caplog: pytest.LogCaptureFixture) -> str:
    out = capsys.readouterr()
    return out.out + out.err + caplog.text


# --- refusals: nothing is imported ---


def test_a_missing_client_id_stops_with_exit_2_and_a_clear_message(
    rig: Rig, capsys: pytest.CaptureFixture[str]
) -> None:
    assert rig.run(client_id="") == 2
    assert "client" in capsys.readouterr().err.lower()
    assert rig.google.import_calls == 0
    assert rig.google.calls == []


def test_a_missing_client_secret_stops_with_exit_2(rig: Rig) -> None:
    assert rig.run(client_secret="") == 2
    assert rig.google.import_calls == 0


def test_no_consent_in_time_stops_with_exit_2_and_imports_nothing(
    rig: Rig, capsys: pytest.CaptureFixture[str]
) -> None:
    rig.consent.code = None
    assert rig.run() == 2
    assert capsys.readouterr().err.strip() != ""
    assert rig.google.import_calls == 0
    assert not rig.progress.exists()
    assert not rig.token.exists()


def test_the_wrong_signed_in_account_imports_nothing(
    rig: Rig, capsys: pytest.CaptureFixture[str], caplog: pytest.LogCaptureFixture
) -> None:
    rig.google.signed_in = OTHER_ADDRESS
    assert rig.run() == 2
    assert rig.google.import_calls == 0
    assert rig.google.imported == []
    said = heard(capsys, caplog)
    assert OTHER_ADDRESS not in said
    assert DEMO_ADDRESS not in said
    assert not rig.progress.exists()


def test_the_address_comparison_ignores_letter_case(rig: Rig) -> None:
    rig.google.signed_in = DEMO_ADDRESS.upper()
    assert rig.run(limit=2) == 0
    assert rig.google.import_calls == 2


def test_a_token_path_outside_the_secrets_folder_is_refused(rig: Rig) -> None:
    assert rig.run(token_path=rig.root / "elsewhere" / "token") == 2
    assert rig.google.import_calls == 0
    assert not (rig.root / "elsewhere").exists()


# --- what is asked of Google ---


def test_the_scopes_are_insert_plus_openid_and_email_and_nothing_else() -> None:
    assert set(synthetic_gmail.SCOPES) == {"openid", "email", INSERT}


def test_the_sign_in_url_asks_only_for_those_scopes_on_the_loopback_redirect(rig: Rig) -> None:
    rig.run(limit=1)
    url = rig.consent.urls[0]
    assert "gmail.insert" in url
    for forbidden in (
        "gmail.readonly",
        "gmail.send",
        "gmail.modify",
        "gmail.compose",
        "mail.google",
    ):
        assert forbidden not in url
    assert "127.0.0.1%3A8765%2Fcallback" in url or "127.0.0.1:8765/callback" in url
    assert CLIENT_SECRET not in url


def test_only_messages_import_is_ever_called(rig: Rig) -> None:
    assert rig.run(limit=5) == 0
    assert rig.google.other_gmail_calls() == []
    assert rig.google.import_calls == 5
    methods = {m for m, p, _ in rig.google.calls if p.endswith("/messages/import")}
    assert methods == {"POST"}


def test_each_import_keeps_the_receive_time_and_never_marks_spam(rig: Rig) -> None:
    assert rig.run(limit=3) == 0
    for call in rig.google.imported:
        assert call["query"]["internalDateSource"] == "receivedTime"
        assert call["query"]["neverMarkSpam"] == "true"
        assert set(call["labels"]) == {"INBOX", "UNREAD"}


def test_the_imported_message_is_the_invented_mail_addressed_to_the_demo_inbox(
    rig: Rig,
) -> None:
    assert rig.run(limit=1) == 0
    parsed = email.message_from_bytes(rig.google.imported[0]["raw"], policy=policy.default)
    assert parsed["X-Synthetic"] == "1"
    assert parsed["Message-ID"] == rig.mails[0].message_id
    assert DEMO_ADDRESS in str(parsed["To"])


def test_every_mail_is_imported_once_when_no_limit_is_given(rig: Rig) -> None:
    assert rig.run() == 0
    assert rig.google.import_calls == len(rig.mails)
    ids = {email.message_from_bytes(c["raw"])["Message-ID"] for c in rig.google.imported}
    assert len(ids) == len(rig.mails)


def test_a_dry_run_makes_no_import_call_and_writes_no_progress(rig: Rig) -> None:
    assert rig.run(dry_run=True) == 0
    assert rig.google.import_calls == 0
    assert not rig.progress.exists()


# --- limit and progress file ---


def test_the_limit_is_honoured(rig: Rig) -> None:
    assert rig.run(limit=7) == 0
    assert rig.google.import_calls == 7


def test_a_second_run_imports_nothing(rig: Rig) -> None:
    assert rig.run() == 0
    first = rig.google.import_calls
    assert rig.run() == 0
    assert rig.google.import_calls == first


def test_a_run_after_a_limited_run_imports_only_the_rest(rig: Rig) -> None:
    assert rig.run(limit=5) == 0
    assert rig.run() == 0
    assert rig.google.import_calls == len(rig.mails)
    ids = [email.message_from_bytes(c["raw"])["Message-ID"] for c in rig.google.imported]
    assert len(ids) == len(set(ids))


def test_the_progress_file_maps_keys_to_gmail_ids_and_holds_no_mail_text(rig: Rig) -> None:
    assert rig.run(limit=3) == 0
    text = rig.progress.read_text(encoding="utf-8")
    data = json.loads(text)
    assert len(data) == 3
    assert all(isinstance(v, str) for v in data.values())
    assert set(data) <= {m.key for m in rig.mails}
    for mail in rig.mails[:3]:
        assert mail.subject not in text
        assert mail.from_addr not in text
    assert DEMO_ADDRESS not in text


def test_a_failed_mail_is_not_recorded_so_a_rerun_tries_it_again(rig: Rig) -> None:
    rig.google.fail_on = {2: 400}
    assert rig.run(limit=3) in (0, 1)
    done = json.loads(rig.progress.read_text(encoding="utf-8"))
    assert rig.mails[1].key not in done
    assert rig.mails[0].key in done
    rig.google.fail_on = {}
    before = rig.google.import_calls
    rig.run(limit=3)
    assert rig.google.import_calls > before
    assert rig.mails[1].key in json.loads(rig.progress.read_text(encoding="utf-8"))


# --- failures, retries and throttle (no real sleeping) ---


def test_five_failures_in_a_row_stop_the_run(rig: Rig, capsys: pytest.CaptureFixture[str]) -> None:
    rig.google.fail_all_with = 400
    code = rig.run()
    assert code != 0
    assert rig.google.import_calls == 5
    assert capsys.readouterr().err.strip() != ""


def test_failures_that_are_not_in_a_row_do_not_stop_the_run(rig: Rig) -> None:
    rig.google.fail_on = {1: 400, 2: 400, 3: 400, 4: 400, 6: 400, 7: 400, 8: 400, 9: 400}
    rig.run()
    assert rig.google.import_calls > 9
    assert len(rig.google.imported) >= len(rig.mails) - 8 - 1


def test_a_rate_limit_answer_is_retried_after_a_wait(rig: Rig) -> None:
    rig.google.fail_on = {1: 429, 2: 429}
    assert rig.run(limit=1) == 0
    assert len(rig.google.imported) == 1
    assert rig.google.import_calls == 3
    assert any(w > 0 for w in rig.sleeper.waits)


def test_a_server_error_is_retried_after_a_wait(rig: Rig) -> None:
    rig.google.fail_on = {1: 503}
    assert rig.run(limit=1) == 0
    assert len(rig.google.imported) == 1
    assert any(w > 0 for w in rig.sleeper.waits)


def test_the_run_is_paced_and_the_pacing_uses_the_injected_sleeper(rig: Rig) -> None:
    assert rig.run(limit=10) == 0
    assert rig.sleeper.waits, "calls must be spaced out"
    assert all(0 < w <= 60 for w in rig.sleeper.waits)


# --- privacy and secrets ---


def test_output_and_logs_hold_counts_only(
    rig: Rig, capsys: pytest.CaptureFixture[str], caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    assert rig.run(limit=6) == 0
    said = heard(capsys, caplog)
    assert said.strip() != ""
    for secret in (ACCESS_TOKEN, REFRESH_TOKEN, CLIENT_SECRET, DEMO_ADDRESS, "auth-code-1"):
        assert secret not in said
    for mail in rig.mails[:6]:
        assert mail.subject not in said
        assert mail.body[:30] not in said
        assert mail.from_addr not in said
    assert "6" in said


def test_failure_output_also_holds_no_secret_or_mail_text(
    rig: Rig, capsys: pytest.CaptureFixture[str], caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    rig.google.fail_all_with = 500
    rig.run()
    said = heard(capsys, caplog)
    for secret in (ACCESS_TOKEN, REFRESH_TOKEN, CLIENT_SECRET, DEMO_ADDRESS):
        assert secret not in said
    for mail in rig.mails[:5]:
        assert mail.subject not in said


def test_the_refresh_token_is_written_only_under_the_secrets_folder(rig: Rig) -> None:
    assert rig.run(limit=2) == 0
    assert rig.token.read_text(encoding="utf-8").strip() == REFRESH_TOKEN
    leaked = [
        p.relative_to(rig.root).as_posix()
        for p in rig.root.rglob("*")
        if p.is_file()
        and ".secrets" not in p.relative_to(rig.root).parts
        and REFRESH_TOKEN in p.read_text(encoding="utf-8", errors="ignore")
    ]
    assert leaked == []


def test_no_mail_file_is_written_by_the_import(rig: Rig) -> None:
    assert rig.run(limit=4) == 0
    stray = [
        p.name
        for p in rig.root.rglob("*")
        if p.suffix.lower() in {".eml", ".mbox", ".msg", ".emlx", ".pdf"}
    ]
    assert stray == []


# --- review fixes: file mode, root check, verified email, PKCE ---
# Assumed new keyword on run_import: secrets_root (Path); token_path must resolve under it.


@pytest.mark.skipif(
    sys.platform == "win32", reason="POSIX file modes do not apply on Windows (ACLs instead)"
)
def test_the_refresh_token_file_is_private_to_the_owner(rig: Rig) -> None:
    assert rig.run(limit=1) == 0
    assert rig.token.stat().st_mode & 0o077 == 0


def test_a_token_path_that_climbs_out_of_the_secrets_root_is_refused(
    rig: Rig, capsys: pytest.CaptureFixture[str]
) -> None:
    sneaky = rig.root / ".secrets" / ".." / "elsewhere" / "token"
    assert rig.run(token_path=sneaky) == 2
    assert rig.google.import_calls == 0
    assert rig.google.calls == []
    assert not (rig.root / "elsewhere").exists()
    assert capsys.readouterr().err.strip() != ""


def test_a_token_path_under_the_injected_root_still_works(rig: Rig) -> None:
    assert rig.run(limit=1) == 0
    assert rig.token.exists()


@pytest.mark.parametrize("verified", [False, None])
def test_an_unverified_or_missing_email_claim_is_refused(rig: Rig, verified: bool | None) -> None:
    rig.google.email_verified = verified
    assert rig.run() == 2
    assert rig.google.import_calls == 0
    assert not rig.progress.exists()
    assert not rig.token.exists()


def _query(url: str) -> dict[str, str]:
    from urllib.parse import parse_qsl, urlsplit

    return dict(parse_qsl(urlsplit(url).query))


def test_the_sign_in_url_carries_an_s256_pkce_challenge(rig: Rig) -> None:
    rig.run(limit=1)
    query = _query(rig.consent.urls[0])
    assert query["code_challenge_method"] == "S256"
    assert len(query["code_challenge"]) >= 43
    assert "=" not in query["code_challenge"]


def test_the_token_request_proves_the_matching_code_verifier(rig: Rig) -> None:
    rig.run(limit=1)
    challenge = _query(rig.consent.urls[0])["code_challenge"]
    verifier = rig.google.token_forms[0]["code_verifier"]
    assert 43 <= len(verifier) <= 128
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    assert base64.urlsafe_b64encode(digest).decode().rstrip("=") == challenge


def test_each_run_uses_a_fresh_verifier(rig: Rig, tmp_path: Path) -> None:
    rig.run(limit=1)
    other = Rig(tmp_path / "second", rig.mails)
    other.run(limit=1)
    assert (
        rig.google.token_forms[0]["code_verifier"] != other.google.token_forms[0]["code_verifier"]
    )


# --- diagnostics: why did an import fail (counts per code, status and reason only) ---

LEAK_TOKEN = "ya29.fake-leak-token-123"  # noqa: S105  (a test value)
LEAK_ADDRESS = "leaky.person" + "@" + "mail-three.test"
SCOPE_HELP = re.compile(
    r"insert.*(not granted|was not|missing)|(not granted|missing).*insert", re.I | re.S
)


def test_a_permission_failure_is_summarised_by_code_status_and_reason(
    rig: Rig, capsys: pytest.CaptureFixture[str]
) -> None:
    rig.google.fail_all_with = 403
    rig.google.error_body = google_error(403, "PERMISSION_DENIED", "insufficientPermissions")
    assert rig.run() == 1
    err = capsys.readouterr().err
    assert "403 PERMISSION_DENIED insufficientPermissions: 5" in err


def test_mixed_failures_are_counted_per_code_status_and_reason(
    rig: Rig, capsys: pytest.CaptureFixture[str]
) -> None:
    rig.google.fail_on = {1: 400, 2: 400, 4: 400}
    rig.google.error_body = google_error(400, "INVALID_ARGUMENT", "invalidArgument")
    rig.run(limit=6)
    err = capsys.readouterr().err
    assert "400 INVALID_ARGUMENT invalidArgument: 3" in err


def test_the_google_error_message_is_never_printed(
    rig: Rig, capsys: pytest.CaptureFixture[str], caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    leaky = f"bad input {LEAK_TOKEN} for {LEAK_ADDRESS}"
    rig.google.fail_all_with = 400
    rig.google.error_body = google_error(400, "INVALID_ARGUMENT", "invalidArgument", leaky)
    rig.run()
    said = heard(capsys, caplog)
    assert "400 INVALID_ARGUMENT invalidArgument" in said
    for private in (LEAK_TOKEN, LEAK_ADDRESS, "bad input"):
        assert private not in said
    for secret in (ACCESS_TOKEN, REFRESH_TOKEN, CLIENT_SECRET, DEMO_ADDRESS):
        assert secret not in said


@pytest.mark.parametrize("body", [b"", b"<html>Bad gateway</html>", b"not json {"])
def test_an_error_without_a_json_body_still_gives_a_status_code_line(
    rig: Rig, capsys: pytest.CaptureFixture[str], body: bytes
) -> None:
    rig.google.fail_all_with = 400
    rig.google.error_body = body
    assert rig.run() == 1
    err = capsys.readouterr().err
    assert re.search(r"\b400\b.*: 5", err)
    assert "Bad gateway" not in err


def test_a_json_error_without_status_or_reason_still_counts_by_code(
    rig: Rig, capsys: pytest.CaptureFixture[str]
) -> None:
    rig.google.fail_all_with = 401
    rig.google.error_body = {"error": "unauthenticated"}
    rig.run()
    assert re.search(r"\b401\b.*: 5", capsys.readouterr().err)


def test_network_errors_are_summarised_as_a_count(
    rig: Rig, capsys: pytest.CaptureFixture[str], caplog: pytest.LogCaptureFixture
) -> None:
    rig.google.network_error = True
    assert rig.run() != 0
    said = heard(capsys, caplog)
    assert "network error: 5" in said
    assert "connection refused" not in said


def test_a_summary_is_shown_when_the_run_finishes_with_some_failures(
    rig: Rig, capsys: pytest.CaptureFixture[str]
) -> None:
    rig.google.fail_on = {2: 403}
    rig.google.error_body = google_error(403, "PERMISSION_DENIED", "insufficientPermissions")
    assert rig.run(limit=4) == 1
    assert "403 PERMISSION_DENIED insufficientPermissions: 1" in capsys.readouterr().err


def test_a_clean_run_prints_counts_only_and_no_failure_summary(
    rig: Rig, capsys: pytest.CaptureFixture[str], caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    assert rig.run(limit=3) == 0
    out = capsys.readouterr()
    assert not re.search(r"\b[45]\d\d\b", out.err)
    said = out.out + out.err + caplog.text
    for private in (ACCESS_TOKEN, REFRESH_TOKEN, CLIENT_SECRET, DEMO_ADDRESS):
        assert private not in said
    for mail in rig.mails[:3]:
        assert mail.subject not in said


# --- granted-scope check ---


@pytest.mark.parametrize(
    "granted", ["openid email", "https://www.googleapis.com/auth/gmail.readonly openid", ""]
)
def test_a_token_without_the_insert_scope_is_refused_before_any_import(
    rig: Rig, capsys: pytest.CaptureFixture[str], granted: str
) -> None:
    rig.google.granted_scope = granted
    assert rig.run() == 2
    err = capsys.readouterr().err
    assert SCOPE_HELP.search(err)
    assert "consent" in err.lower()
    assert rig.google.import_calls == 0
    assert not rig.token.exists()
    assert not rig.progress.exists()
    for secret in (ACCESS_TOKEN, REFRESH_TOKEN, CLIENT_SECRET, DEMO_ADDRESS):
        assert secret not in err


def test_the_insert_scope_among_others_passes_the_check(rig: Rig) -> None:
    rig.google.granted_scope = (
        "email openid https://www.googleapis.com/auth/gmail.insert extra.scope"
    )
    assert rig.run(limit=2) == 0
    assert rig.google.import_calls == 2


def test_a_token_response_without_a_scope_field_goes_on(rig: Rig) -> None:
    rig.google.granted_scope = None
    assert rig.run(limit=2) == 0
    assert rig.google.import_calls == 2
