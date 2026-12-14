"""The product shows one name, "MailDesk AI" (rename plan, PR 2: docs, design, config text).

Lowercase identifiers (`src/zyrox`, `zyrox-local`, repo names) and the env names
(`ZYROX_AUTO_LOCK`, `ZYROX_TEST_SECRET`, `ZYROX_NOT_SET`) are not display names and never match.
Dated history (ADR-0001, decisions-log rows before 2026-12-14, dated spec answers) and the text
that explains the rename itself (ADR-0027, the rename row) are allowed to keep the old names.
"""

import re
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).parents[2]

FORBIDDEN = [
    re.compile(r"Zyrox Hexa"),
    re.compile(r"\bHexa\b"),
    re.compile(r"ZYROX AI"),
    re.compile(r"Zyrox AI"),
    re.compile(r"\bZyrox\b"),
    re.compile(r"\bZYROX\b"),
    re.compile(r"zyroxai\.in"),
]
DOC_FILES = ("README.md", "CLAUDE.md", "plan.md", "runbooks/ai-ops.md")
DOC_PREFIXES = ("docs/", "design/")
SKIP_SUFFIXES = (".png", ".ico", ".woff", ".woff2", ".jpg", ".jpeg", ".gif")
HISTORY_FILES_ADR_0001 = re.compile(r"^docs/adr/0001-.*\.md$")
ADR_0027 = re.compile(r"^docs/adr/0027-.*\.md$")
DATED_ROW = re.compile(r"^\|\s*(\d{4}-\d{2}-\d{2})\s*\|")
RENAME_WORDS = re.compile(r"MailDesk|rename", re.IGNORECASE)


def git_files() -> list[str]:
    git = shutil.which("git") or "git"
    out = subprocess.run(  # noqa: S603
        [git, "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout.splitlines()
    return [f for f in out if (ROOT / f).is_file()]  # files deleted in the tree are fine


def scanned_files() -> list[str]:
    return [
        f
        for f in git_files()
        if (f in DOC_FILES or f.startswith(DOC_PREFIXES))
        and not f.endswith(SKIP_SUFFIXES)
        and not HISTORY_FILES_ADR_0001.match(f)
        and not ADR_0027.match(f)
    ]


def line_is_allowed_history(name: str, line: str) -> bool:
    if name == "docs/decisions-log.md":
        row = DATED_ROW.match(line)
        if row and row.group(1) < "2026-12-14":
            return True
        return bool(RENAME_WORDS.search(line))
    if name == "docs/01-product-spec.md":
        # dated answers are kept as history; the new dated answer names MailDesk AI
        return bool(re.search(r"Answer \(2026-12-0\d\)", line)) or "MailDesk" in line
    return False


def read(path: str) -> str:
    return (ROOT / path).read_text(encoding="utf-8")


def test_the_scan_covers_the_docs_and_design_files() -> None:
    files = scanned_files()
    for expected in ("README.md", "CLAUDE.md", "plan.md", "docs/01-product-spec.md"):
        assert expected in files
    assert any(f.startswith("design/screens/") for f in files)
    assert "design/tokens.css" in files


def test_no_old_display_name_appears_in_docs_and_design() -> None:
    hits = []
    for name in scanned_files():
        text = (ROOT / name).read_text(encoding="utf-8", errors="ignore")
        for number, line in enumerate(text.splitlines(), start=1):
            if line_is_allowed_history(name, line):
                continue
            for pattern in FORBIDDEN:
                if pattern.search(line):
                    hits.append(f"{name}:{number}: {pattern.pattern}")
    assert hits == []


def test_the_logo_files_are_gone() -> None:
    files = git_files()
    assert "design/logo.svg" not in files
    assert not [f for f in files if f.startswith("design/screens/") and "logo" in f.lower()]


def test_every_design_screen_title_uses_the_new_name() -> None:
    screens = [f for f in git_files() if f.startswith("design/screens/") and f.endswith(".dc.html")]
    assert len(screens) == 10
    for f in screens:
        title = re.search(r"<title>(.*?)</title>", read(f))
        assert title is not None, f
        assert title.group(1).startswith("MailDesk AI"), f


def test_the_design_tokens_comment_and_chat_author_use_the_new_name() -> None:
    assert "MailDesk AI" in read("design/tokens.css").splitlines()[0]
    assert "'MailDesk AI'" in read("design/screens/Chats.dc.html")


def test_the_ui_spec_says_no_logo_and_plain_text_title() -> None:
    text = read("docs/02-ui-spec.md")
    assert "MailDesk AI" in text
    assert re.search(r"no logo", text, re.IGNORECASE)


def test_the_product_spec_has_a_dated_answer_for_the_new_name() -> None:
    text = read("docs/01-product-spec.md")
    assert re.search(r"2026-12-14[^\n]*MailDesk AI|MailDesk AI[^\n]*2026-12-14", text)
    # the older dated answer stays as history
    assert "2026-12-04" in text


def test_the_google_setup_doc_uses_the_new_app_name() -> None:
    assert "MailDesk AI" in read("docs/07-google-cloud-setup.md")


def test_the_grafana_dashboard_title_is_renamed_but_uid_and_file_stay() -> None:
    path = "infra/local/grafana/dashboards/zyrox-ai-ops.json"
    text = read(path)
    assert '"title": "MailDesk AI Ops"' in text
    assert "Zyrox AI Ops" not in text
    assert "MailDesk AI Ops" in read("runbooks/ai-ops.md")
    assert "MailDesk AI Ops" in read("docs/adr/0017-ai-observability.md")


def test_the_agent_files_first_line_names_the_new_product() -> None:
    agents = sorted((ROOT / ".claude/agents").glob("*.md"))
    assert {a.name for a in agents} >= {
        "coder.md",
        "devops.md",
        "planner.md",
        "qa.md",
        "reviewer.md",
        "tester.md",
    }
    for agent in agents:
        lines = agent.read_text(encoding="utf-8").splitlines()
        body = lines[lines.index("---", 1) + 1 :]  # after the front matter
        first = next(line for line in body if line.strip())
        assert "MailDesk AI" in first, agent.name
        assert not any(p.search(first) for p in FORBIDDEN), agent.name


def test_adr_0027_records_the_rename() -> None:
    found = sorted((ROOT / "docs/adr").glob("0027-*.md"))
    assert len(found) == 1
    text = found[0].read_text(encoding="utf-8")
    assert re.search(r"status\W+accepted", text, re.IGNORECASE)
    assert "MailDesk AI" in text
    # package, folder, env var, bucket, docker and repo names stay `zyrox`
    for key in ("package", "folder", "env", "bucket", "docker", "repo"):
        assert re.search(key, text, re.IGNORECASE), key
    assert "`zyrox`" in text or "src/zyrox" in text
    assert re.search(r"consent screen", text, re.IGNORECASE)
    assert re.search(r"2FA|authenticator|one-time|OTP|TOTP", text)
    assert re.search(r"unchanged|stay|not change", text, re.IGNORECASE)


def test_claude_md_commands_list_make_test_db() -> None:
    text = read("CLAUDE.md")
    block = text.split("## Commands", 1)[1].split("```", 2)[1]
    assert re.search(r"^make test-db\s+#", block, re.MULTILINE)
    assert "make test-db" in block and "platform_test" in block


def test_decisions_log_has_the_2026_12_14_acceptances_by_ajit() -> None:
    rows = [
        line
        for line in read("docs/decisions-log.md").splitlines()
        if line.startswith("| 2026-12-14")
    ]
    joined = "\n".join(rows)

    def row_with(*words: str) -> str:
        for r in rows:
            if "pending" in r.lower() or "open:" in r.lower():
                continue  # a still-pending row is not an acceptance
            if all(re.search(w, r, re.IGNORECASE) for w in words):
                return r
        raise AssertionError(f"no 2026-12-14 row mentions {words}")

    for r in (
        row_with("CSV", "defer"),
        row_with("ADR-0023", "6"),
        row_with("one-active-source|one active source", "409"),
        row_with("refund status"),
        row_with("complaint"),
        row_with("language"),
        row_with("who sees drafts|sees drafts"),
    ):
        assert re.search(r"Ajit", r)
    # the safe defaults are marked POC-only with a revisit note
    assert re.search(r"POC", row_with("who sees drafts|sees drafts"))
    assert re.search(r"revisit", joined, re.IGNORECASE)
    rename = row_with("MailDesk")
    assert re.search(r"Grafana", rename)
    assert re.search(r"2FA|re-enrol|enrol", rename, re.IGNORECASE)
    assert re.search(r"history", rename, re.IGNORECASE)
    assert re.search(r"consent", rename, re.IGNORECASE)
    assert re.search(r"\.claude/agents|agents", rename)
    assert re.search(r"Ajit", rename)


def test_plan_has_the_hardening_task_after_m5_2d() -> None:
    text = read("plan.md")
    m = re.search(r"^###[^\n]*(?:hardening|Hardening)[^\n]*$", text, re.MULTILINE)
    assert m is not None, "no hardening task heading in plan.md"
    section = text[m.start() :].split("\n### ", 1)[0]
    # it comes after the M5.2 composer section (which holds M5.2d)
    assert text.index("### M5.2 ") < m.start()
    for key in (
        "trace_id",
        "manifest_id",
        r"deferral",
        r"cache[^\n]*cop",
        "known_names",
        "120",
        r"44\s?px",
    ):
        assert re.search(key, section, re.IGNORECASE), key


def test_plan_notes_that_syn1_is_done_with_800_mails_on_12_dec() -> None:
    text = read("plan.md")
    assert re.search(r"800[^\n]*(demo )?Gmail[^\n]*12 Dec|12 Dec[^\n]*800[^\n]*Gmail", text)


def test_plan_has_the_rename_task_marked_done() -> None:
    text = read("plan.md")
    m = re.search(r"^###[^\n]*(?:MailDesk|rename)[^\n]*$", text, re.MULTILINE | re.IGNORECASE)
    assert m is not None, "no rename task heading in plan.md"
    section = text[m.start() :].split("\n### ", 1)[0]
    assert re.search(r"\*\*Status:\*\*\s*done", section)
    assert "MailDesk AI" in section


def test_the_guard_ignores_identifiers_and_env_names_that_must_stay() -> None:
    allowed = [
        "from zyrox.auth import totp",
        "src/zyrox/common/db.py",
        "ZYROX_AUTO_LOCK=1",
        "ZYROX_TEST_SECRET",
        "ZYROX_NOT_SET",
        "bucket zyrox-local",
        "git clone https://github.com/example/zyrox-platform.git",
        "cd zyrox-hexa",
    ]
    for line in allowed:
        assert not any(p.search(line) for p in FORBIDDEN), line


def test_the_guard_catches_every_old_variant() -> None:
    for bad in ("Zyrox Hexa", "Hexa", "ZYROX AI", "Zyrox AI", "Zyrox", "ZYROX", "zyroxai.in"):
        assert any(p.search(f"Welcome to {bad} today") for p in FORBIDDEN), bad
