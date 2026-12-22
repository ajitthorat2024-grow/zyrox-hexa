"""scripts/laptop/pack.py: the parts that can be checked without Docker or real data."""

import inspect
import json
import shutil
import subprocess
import tarfile
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

import pytest

from scripts.laptop import pack


def make_stage(root: Path) -> Path:
    stage = root / "stage"
    (stage / "db").mkdir(parents=True)
    (stage / "files").mkdir()
    (stage / "db" / "platform.dump").write_bytes(b"fake dump bytes")
    (stage / "files" / "settings.example").write_text("FAKE=1", encoding="utf-8")
    return stage


def test_manifest_lists_every_file_with_size_and_sha256(tmp_path: Path) -> None:
    stage = make_stage(tmp_path)
    manifest = pack.build_manifest(stage, {"git_head": "abc"})
    assert set(manifest["files"]) == {"db/platform.dump", "files/settings.example"}
    entry = manifest["files"]["db/platform.dump"]
    assert entry["size"] == len(b"fake dump bytes")
    assert len(entry["sha256"]) == 64
    assert manifest["git_head"] == "abc"


def test_verify_hashes_passes_then_catches_change_missing_and_extra(tmp_path: Path) -> None:
    stage = make_stage(tmp_path)
    manifest = pack.build_manifest(stage, {})
    assert pack.verify_hashes(stage, manifest) == []
    (stage / "db" / "platform.dump").write_bytes(b"changed")
    (stage / "files" / "settings.example").unlink()
    (stage / "extra.txt").write_text("x", encoding="utf-8")
    problems = " | ".join(pack.verify_hashes(stage, manifest))
    assert "checksum differs: db/platform.dump" in problems
    assert "missing: files/settings.example" in problems
    assert "not in manifest: extra.txt" in problems


def test_verify_hashes_rejects_a_path_that_climbs_out(tmp_path: Path) -> None:
    stage = make_stage(tmp_path)
    manifest = {"files": {"../outside.txt": {"size": 1, "sha256": "0" * 64}}}
    assert any("unsafe" in p for p in pack.verify_hashes(stage, manifest))


@pytest.mark.parametrize(
    "rel",
    [
        "src/zyrox/__pycache__/a.pyc",
        "apps/dashboard/node_modules/x/index.js",
        ".venv/Scripts/python.exe",
        "apps/dashboard/.next/cache/a",
        ".mypy_cache/x",
        "worker.out.log",
        ".coverage",
        "apps/dashboard/tsconfig.tsbuildinfo",
        "zyrox-backup-work/anything",
        "old.tar.gz",
        "backup.gpg",
        ".git/config",
    ],
)
def test_deny_list_skips_caches_build_output_and_archives(rel: str) -> None:
    assert pack.is_denied(rel)


@pytest.mark.parametrize(
    "rel",
    [".env", ".secrets/store/a.json", "local-mail/a.eml", ".claude/reports/x-plan.md"],
)
def test_allow_list_keeps_local_state_names(rel: str) -> None:
    assert not pack.is_denied(rel)
    assert pack.is_safe_rel(rel)


@pytest.mark.parametrize("rel", ["../x", "a/../../x", "/etc/x", "C:/x", "C:\\x", ""])
def test_unsafe_relative_paths_are_refused(rel: str) -> None:
    assert not pack.is_safe_rel(rel)


def test_status_paths_only_untracked_and_ignored() -> None:
    raw = b"?? docs/new.md\0!! .env\0!! .secrets/\0 M src/changed.py\0A  src/added.py\0"
    assert pack.parse_status_paths(raw) == ["docs/new.md", ".env", ".secrets"]
    chosen = pack.select_local_paths(["docs/new.md", ".env", "a/__pycache__/b.pyc", "../bad"])
    assert chosen == [".env", "docs/new.md"]


def test_expand_files_walks_folders_and_skips_denied(tmp_path: Path) -> None:
    (tmp_path / "keep").mkdir()
    (tmp_path / "keep" / "a.example").write_text("1", encoding="utf-8")
    (tmp_path / "keep" / "__pycache__").mkdir()
    (tmp_path / "keep" / "__pycache__" / "b.pyc").write_text("2", encoding="utf-8")
    (tmp_path / "single.example").write_text("3", encoding="utf-8")
    assert pack.expand_files(tmp_path, ["keep", "single.example", "absent"]) == [
        "keep/a.example",
        "single.example",
    ]


def test_archive_name_is_utc_and_sortable() -> None:
    name = pack.archive_name(datetime(2026, 12, 22, 7, 5, 9, tzinfo=UTC))
    assert name == "zyrox-backup-20261222T070509Z.tar.gz.gpg"


def test_gpg_commands_never_put_the_passphrase_in_argv(tmp_path: Path) -> None:
    value = "correct-horse-battery"
    key_file = tmp_path / "key.example"
    key_file.write_text(value, encoding="utf-8")
    for build in (pack.gpg_encrypt_argv, pack.gpg_decrypt_argv):
        argv = build("gpg", tmp_path / "in", tmp_path / "out", str(key_file))
        assert value not in " ".join(argv)
        assert "--passphrase" not in argv  # only --passphrase-file, which holds a path
        assert "--passphrase-file" in argv
        interactive = build("gpg", tmp_path / "in", tmp_path / "out", None)
        assert not any(a.startswith("--passphrase") for a in interactive)
    encrypt = pack.gpg_encrypt_argv("gpg", tmp_path / "in", tmp_path / "out", None)
    assert encrypt[encrypt.index("--cipher-algo") : encrypt.index("--cipher-algo") + 6] == [
        "--cipher-algo",
        "AES256",
        "--s2k-mode",
        "3",
        "--s2k-count",
        "65011712",
    ]


def test_missing_passphrase_file_is_an_error_without_echoing_a_value(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv(pack.KEY_FILE_ENV, str(tmp_path / "nope"))
    with pytest.raises(pack.PackError) as caught:
        pack.passphrase_file()
    assert str(tmp_path) not in str(caught.value)


def test_backup_copies_local_files_without_reading_them_as_text() -> None:
    source = inspect.getsource(pack.cmd_backup)
    assert "read_text" not in source
    assert "read_bytes" not in source
    assert "shutil.copy2(repo / rel" in source


def test_split_and_reassemble_round_trip(tmp_path: Path) -> None:
    archive = tmp_path / "zyrox-backup-20261222T000000Z.tar.gz.gpg"
    payload = bytes(range(256)) * 40
    archive.write_bytes(payload)
    parts = pack.split_file(archive, limit=3000)
    assert not archive.exists()
    assert [p.name[-8:] for p in parts][:2] == [".part001", ".part002"]
    assert all(p.stat().st_size <= 3000 for p in parts)
    # restore can start from the plain name or from the first part
    work = tmp_path / "work"
    work.mkdir()
    for start in (archive, parts[0]):
        joined = pack.resolve_archive(start, work)
        assert joined.read_bytes() == payload
        joined.unlink()


def test_resolve_archive_returns_a_whole_file_as_is(tmp_path: Path) -> None:
    archive = tmp_path / "zyrox-backup-20261222T000000Z.tar.gz.gpg"
    archive.write_bytes(b"x")
    assert pack.resolve_archive(archive, tmp_path) == archive
    with pytest.raises(pack.PackError):
        pack.resolve_archive(tmp_path / "zyrox-backup-19990101T000000Z.tar.gz.gpg", tmp_path)


def test_prune_keeps_the_newest_three_archives_and_their_parts(tmp_path: Path) -> None:
    names = [f"zyrox-backup-2026122{d}T000000Z.tar.gz.gpg" for d in range(1, 6)]
    for name in names:
        (tmp_path / name).write_bytes(b"x")
    (tmp_path / f"{names[0]}.part001").write_bytes(b"x")
    (tmp_path / "README.md").write_text("keep", encoding="utf-8")
    removed = pack.prune_archives(tmp_path)
    assert removed == names[:2]
    left = sorted(p.name for p in tmp_path.iterdir())
    assert left == ["README.md", *names[2:]]


@pytest.mark.parametrize(
    ("url", "slug"),
    [
        ("https://github.com/acme/private-backup.git", "acme/private-backup"),
        ("git@github.com:acme/private-backup.git", "acme/private-backup"),
        ("https://user@github.com/acme/private-backup", "acme/private-backup"),
        ("https://example.com/acme/x.git", None),
        ("/some/local/path", None),
    ],
)
def test_repo_slug(url: str, slug: str | None) -> None:
    assert pack.repo_slug(url) == slug


def fake_gh(visibility: str, seen: list[list[str]]) -> pack.Runner:
    def runner(argv: Sequence[str]) -> str:
        seen.append(list(argv))
        return json.dumps({"visibility": visibility})

    return runner


def test_push_allowed_only_for_a_private_repo() -> None:
    seen: list[list[str]] = []
    url = "https://github.com/acme/private-backup.git"
    assert pack.check_push_allowed(url, fake_gh("PRIVATE", seen)) == "acme/private-backup"
    assert seen[0][:3] == ["gh", "repo", "view"]
    assert "--json" in seen[0]
    assert "visibility" in seen[0]


@pytest.mark.parametrize("visibility", ["PUBLIC", "INTERNAL", ""])
def test_push_refused_when_not_private(visibility: str) -> None:
    with pytest.raises(pack.PackError, match="not PRIVATE"):
        pack.check_push_allowed("https://github.com/acme/x.git", fake_gh(visibility, []))


@pytest.mark.parametrize(
    "url",
    [
        "https://github.com/ajitthorat2024-grow/zyrox-hexa.git",
        "git@github.com:AjitThorat2024-Grow/Zyrox-Hexa.git",
    ],
)
def test_push_refused_for_the_public_repo_even_if_gh_says_private(url: str) -> None:
    seen: list[list[str]] = []
    with pytest.raises(pack.PackError, match="PUBLIC"):
        pack.check_push_allowed(url, fake_gh("PRIVATE", seen))
    assert seen == []  # refused before asking


def test_push_refused_for_an_unknown_remote_or_when_gh_fails() -> None:
    with pytest.raises(pack.PackError, match="recognise"):
        pack.check_push_allowed("https://example.com/a/b.git", fake_gh("PRIVATE", []))

    def broken(argv: Sequence[str]) -> str:
        raise pack.PackError("gh failed")

    with pytest.raises(pack.PackError, match="could not confirm"):
        pack.check_push_allowed("https://github.com/acme/x.git", broken)


def test_compare_counts_reports_differences_by_table_name_only() -> None:
    assert pack.compare_counts({"public.a": 2, "public.b": 0}, {"public.a": 2, "public.b": 0}) == []
    problems = pack.compare_counts({"public.a": 2, "public.b": 1}, {"public.a": 3, "public.c": 1})
    assert len(problems) == 3
    assert pack.parse_counts("public.a|5\nnoise\npublic.b|x\n") == {"public.a": 5}


def test_role_statements_skip_roles_that_already_exist() -> None:
    sql = 'CREATE ROLE app;\nALTER ROLE app WITH LOGIN;\nCREATE ROLE "demo reader";\n-- comment\n'
    kept = pack.filter_role_statements(sql, {"app"})
    assert kept == ['CREATE ROLE "demo reader";']


def test_claude_memory_dir_uses_the_sanitised_repo_path(tmp_path: Path) -> None:
    repo = tmp_path / "my repo"
    repo.mkdir()
    wanted = pack.safe_name(str(repo.resolve()))
    projects = tmp_path / "home" / ".claude" / "projects"
    (projects / wanted).mkdir(parents=True)
    assert pack.claude_memory_dir(repo, tmp_path / "home") == projects / wanted / "memory"


def test_wipe_removes_the_folder(tmp_path: Path) -> None:
    folder = tmp_path / "plain"
    folder.mkdir()
    (folder / "a.example").write_bytes(b"data" * 10)
    pack.wipe(folder)
    assert not folder.exists()


def test_private_tmp_is_created_and_wiped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ZYROX_PACK_TMP", str(tmp_path))
    work = pack.private_tmp()
    assert work.parent == tmp_path
    pack.wipe(work)
    assert not work.exists()


def test_dry_run_changes_nothing_and_needs_no_docker(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(pack, "find_gpg", lambda: "gpg")
    monkeypatch.setattr(pack, "discover_local", lambda repo, skipped=None: [".env", "a.example"])
    monkeypatch.setattr(pack, "claude_memory_dir", lambda repo: tmp_path / "none")
    out = tmp_path / "out"
    code = pack.main(["backup", "--out", str(out), "--dry-run", "--repo", str(tmp_path)])
    assert code == 0
    assert not out.exists()
    printed = capsys.readouterr().out
    assert "local-only files: 2" in printed
    assert ".env" not in printed  # counts only, never names of secret files


def test_failure_exit_code_is_nonzero_and_message_has_no_details(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    code = pack.main(["verify", str(tmp_path / "missing.tar.gz.gpg")])
    assert code == 1
    assert "ERROR" in capsys.readouterr().err


@pytest.mark.skipif(shutil.which("gpg") is None, reason="gpg is not installed")
def test_gpg_round_trip_with_a_throwaway_passphrase_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    key_file = tmp_path / "key.example"
    key_file.write_text("throwaway-test-value", encoding="utf-8")
    monkeypatch.setenv(pack.KEY_FILE_ENV, str(key_file))
    stage = make_stage(tmp_path)
    manifest = pack.build_manifest(stage, {"counts": {}})
    (stage / "MANIFEST.json").write_text(json.dumps(manifest), encoding="utf-8")
    tarball = tmp_path / "t.tar.gz"
    with tarfile.open(tarball, "w:gz") as archive:
        for item in sorted(stage.rglob("*")):
            archive.add(item, arcname=item.relative_to(stage).as_posix(), recursive=False)
    gpg = pack.find_gpg()
    encrypted = tmp_path / pack.archive_name(datetime.now(UTC))
    pack.run(pack.gpg_encrypt_argv(gpg, tarball, encrypted, pack.passphrase_file()))
    assert b"fake dump bytes" not in encrypted.read_bytes()
    work = tmp_path / "work"
    work.mkdir()
    opened, loaded = pack.open_archive(encrypted, work)
    assert (opened / "db" / "platform.dump").read_bytes() == b"fake dump bytes"
    assert set(loaded["files"]) == set(manifest["files"])
    # a wrong passphrase fails closed
    key_file.write_text("wrong-value", encoding="utf-8")
    with pytest.raises(pack.PackError):
        pack.run(pack.gpg_decrypt_argv(gpg, encrypted, work / "bad", pack.passphrase_file()))


def url_runner(fetch: str, push: str) -> pack.Runner:
    def runner(argv: Sequence[str]) -> str:
        if argv[:2] == ["gh", "repo"]:
            return json.dumps({"visibility": "PRIVATE"})
        return push if "--push" in argv else fetch

    return runner


def test_push_url_pointing_at_the_public_repo_is_refused(tmp_path: Path) -> None:
    private = "https://github.com/acme/private-backup.git"
    public = "git@github.com:ajitthorat2024-grow/zyrox-hexa.git"
    assert pack.check_remotes_allowed(tmp_path, url_runner(private, private)) == (
        "acme/private-backup"
    )
    with pytest.raises(pack.PackError, match="PUBLIC"):
        pack.check_remotes_allowed(tmp_path, url_runner(private, public))
    with pytest.raises(pack.PackError, match="PUBLIC"):
        pack.check_remotes_allowed(tmp_path, url_runner(public, private))


def test_fetch_and_push_urls_must_name_the_same_repo(tmp_path: Path) -> None:
    with pytest.raises(pack.PackError, match="different"):
        pack.check_remotes_allowed(
            tmp_path,
            url_runner("https://github.com/acme/a.git", "https://github.com/acme/b.git"),
        )


def test_passphrase_file_inside_the_repo_is_refused(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    inside_repo = pack.repo_root() / "scripts" / "laptop" / "not-a-real-key.example"
    inside_repo.write_text("fake", encoding="utf-8")
    try:
        monkeypatch.setenv(pack.KEY_FILE_ENV, str(inside_repo))
        with pytest.raises(pack.PackError, match="inside the repository"):
            pack.passphrase_file()
    finally:
        inside_repo.unlink()
    outside = tmp_path / "key.example"
    outside.write_text("fake", encoding="utf-8")
    monkeypatch.setenv(pack.KEY_FILE_ENV, str(outside))
    assert pack.passphrase_file() == str(outside)


def test_problem_summary_has_counts_and_top_folders_only() -> None:
    text = pack.problem_summary(
        [
            "missing: .secrets/store/someone-token.json",
            "checksum differs: .secrets/a.json",
            "checksum differs: db/platform.dump",
        ]
    )
    assert text == ".secrets: 2, db: 1"
    assert "someone" not in text


def test_gpg_uses_sha512_for_the_key_derivation(tmp_path: Path) -> None:
    argv = pack.gpg_encrypt_argv("gpg", tmp_path / "a", tmp_path / "b", None)
    assert argv[argv.index("--s2k-digest-algo") + 1] == "SHA512"


def test_files_over_the_size_limit_are_counted_as_skipped(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(pack, "MAX_LOCAL_FILE", 3)
    (tmp_path / "small.example").write_text("abc", encoding="utf-8")
    (tmp_path / "big.example").write_text("abcdef", encoding="utf-8")
    skipped: list[str] = []
    assert pack.expand_files(tmp_path, ["small.example", "big.example"], skipped) == [
        "small.example"
    ]
    assert skipped == ["big.example"]


def test_database_check_counts_every_non_system_schema() -> None:
    assert "'public'" not in pack.NON_SYSTEM_TABLES_SQL
    assert "not in ('pg_catalog', 'information_schema')" in pack.NON_SYSTEM_TABLES_SQL


def restore_stub(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, actual: dict[str, int]
) -> tuple[Path, dict[str, object], list[str]]:
    (tmp_path / "db").mkdir()
    (tmp_path / "db" / "globals.sql").write_text("", encoding="utf-8")
    calls: list[str] = []
    monkeypatch.setattr(pack, "compose_up", lambda repo, *services: None)
    monkeypatch.setattr(pack, "postgres_container", lambda repo: "cid")
    monkeypatch.setattr(pack, "database_names", lambda cid: {"platform", "demo_customers"})
    monkeypatch.setattr(pack, "table_counts", lambda cid, database: actual)

    def fake_psql(cid: str, database: str, sql_text: str) -> str:
        return "3" if "count(*)" in sql_text else "app owner"

    monkeypatch.setattr(pack, "psql", fake_psql)

    def fake_s3(*args: object) -> None:
        calls.append("s3")

    monkeypatch.setattr(pack, "restore_s3", fake_s3)

    def fake_restore(*args: object) -> int:
        calls.append("restore")
        return 0

    monkeypatch.setattr(pack, "restore_database", fake_restore)
    tables = {"public.a": 2}
    manifest: dict[str, object] = {
        "counts": {"tables": {"platform": tables, "demo_customers": tables}, "s3_objects": 1}
    }
    return tmp_path, manifest, calls


def test_kept_database_that_differs_from_the_backup_fails_with_a_clear_message(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    stage, manifest, calls = restore_stub(monkeypatch, tmp_path, {"public.a": 9})
    with pytest.raises(pack.PackError, match="rerun with --force to replace it"):
        pack.restore_data(tmp_path, stage, manifest, dry=False, force=False)
    assert calls == []  # nothing was replaced


def test_kept_database_that_matches_is_left_alone(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    stage, manifest, calls = restore_stub(monkeypatch, tmp_path, {"public.a": 2})
    pack.restore_data(tmp_path, stage, manifest, dry=False, force=False)
    assert calls == ["s3"]  # databases kept, only the object store step ran


def test_force_replaces_a_database_that_differs(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    stage, manifest, calls = restore_stub(monkeypatch, tmp_path, {"public.a": 2})
    pack.restore_data(tmp_path, stage, manifest, dry=False, force=True)
    assert calls.count("restore") == 2


def test_backup_refuses_when_the_object_store_volume_is_missing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(pack, "find_gpg", lambda: "gpg")
    monkeypatch.setattr(pack, "passphrase_file", lambda: None)
    monkeypatch.setattr(pack, "discover_local", lambda repo, skipped=None: [])
    monkeypatch.setattr(pack, "claude_memory_dir", lambda repo: tmp_path / "none")
    monkeypatch.setattr(pack, "postgres_container", lambda repo: "cid")

    def fake_run(argv: Sequence[str], **kwargs: object) -> subprocess.CompletedProcess[bytes]:
        return subprocess.CompletedProcess(list(argv), 1, b"", b"")

    monkeypatch.setattr(pack, "run", fake_run)
    out = tmp_path / "out"
    assert pack.main(["backup", "--out", str(out), "--repo", str(tmp_path)]) == 1
    assert not list(out.glob("*")) if out.exists() else True


def test_backup_verifies_before_it_pushes_or_prunes() -> None:
    source = inspect.getsource(pack.cmd_backup)
    assert source.index("verify_archive(") < source.index("push_archive(")
    assert source.index("check_remotes_allowed(") < source.index("verify_archive(")
