"""Back up and restore everything this laptop holds that git does not (new-laptop setup).

    python scripts/laptop/pack.py backup  --out <dir> [--push-to <clone of the PRIVATE backup repo>]
    python scripts/laptop/pack.py verify  <archive>
    python scripts/laptop/pack.py restore <archive> --repo <path> [--force]

Python standard library only, so it runs before `uv sync`. One archive, encrypted with a
passphrase (gpg symmetric AES256). The passphrase is typed into gpg's own prompt, or read from
the file named in ZYROX_BACKUP_PASSPHRASE_FILE (for tests). It is never an argument and never
printed. Output shows steps and counts only: no data, no file contents, no secret values.
See docs/runbooks/new-laptop.md.
"""

import argparse
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
from collections.abc import Callable, Iterable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, BinaryIO

PUBLIC_REPO = "ajitthorat2024-grow/zyrox-hexa"
DATABASES = ("platform", "demo_customers")
SCRATCH_DB = "platform_verify"
S3_VOLUME = "zyrox_s3data"
KEY_FILE_ENV = "ZYROX_BACKUP_PASSPHRASE_FILE"
ARCHIVE_PREFIX = "zyrox-backup-"
ARCHIVE_SUFFIX = ".tar.gz.gpg"
PART_LIMIT = 90 * 1024 * 1024
KEEP_NEWEST = 3
MAX_LOCAL_FILE = 200 * 1024 * 1024
GPG_ARGS = (
    "--cipher-algo",
    "AES256",
    "--s2k-mode",
    "3",
    "--s2k-count",
    "65011712",
    "--s2k-digest-algo",
    "SHA512",
)

# Local-only files that are needed to run the stack. Existence is checked; nothing is read here.
KNOWN_LOCAL = (
    ".env",
    ".env.local",
    ".env.production",
    "apps/dashboard/.env.local",
    ".secrets",
    "local-mail",
    "infra/local/prometheus/metrics_token",
    ".claude/reports",
    ".claude/settings.local.json",
    ".vscode",
    "apps/dashboard/AGENTS.md",
    "docs/demo-checklist.md",
    "docs/design",
    "docs/metrics-snapshot.md",
)
# Anything under these folder names, or matching these file names, is rebuilt, never saved.
DENY_PARTS = frozenset(
    {
        "__pycache__",
        "node_modules",
        ".venv",
        ".next",
        ".git",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        ".terraform",
        "dist",
        "out",
        "build",
        "test-results",
        "playwright-report",
        "zyrox-backup-work",
        ".work",
    }
)
DENY_SUFFIXES = (".pyc", ".tsbuildinfo", ".log", ".tar.gz", ".gpg")
DENY_NAMES = frozenset({".coverage", "next-env.d.ts"})


class PackError(Exception):
    """A step failed. The message never carries data or secrets."""


Runner = Callable[[Sequence[str]], str]


# ---------------------------------------------------------------------------------------------
# Small pure helpers (unit tested)
# ---------------------------------------------------------------------------------------------


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def is_denied(rel: str) -> bool:
    """True for caches, build output and logs that are rebuilt on the new laptop."""
    parts = rel.replace("\\", "/").strip("/").split("/")
    if any(part in DENY_PARTS for part in parts):
        return True
    name = parts[-1]
    return name in DENY_NAMES or name.endswith(DENY_SUFFIXES)


def is_safe_rel(rel: str) -> bool:
    """A relative path inside the repo: no drive, no leading slash, no '..'."""
    text = rel.replace("\\", "/")
    if not text or text.startswith("/") or re.match(r"^[A-Za-z]:", text):
        return False
    return ".." not in text.split("/")


def parse_status_paths(raw: bytes) -> list[str]:
    """Paths from `git status --porcelain -z --ignored` that are untracked or ignored."""
    paths: list[str] = []
    for entry in raw.split(b"\0"):
        text = entry.decode("utf-8", "replace")
        if len(text) > 3 and text[:2] in ("??", "!!"):
            paths.append(text[3:].rstrip("/"))
    return paths


def select_local_paths(candidates: Iterable[str]) -> list[str]:
    """Keep what is not denied, de-duplicated and sorted."""
    return sorted({c for c in candidates if is_safe_rel(c) and not is_denied(c)})


def expand_files(repo: Path, rels: Iterable[str], skipped: list[str] | None = None) -> list[str]:
    """Turn files and folders into a sorted list of file paths (relative, with '/')."""
    found: set[str] = set()
    for rel in rels:
        target = repo / rel
        if target.is_file():
            found.add(rel)
        elif target.is_dir():
            for item in target.rglob("*"):
                sub = item.relative_to(repo).as_posix()
                if item.is_file() and not is_denied(sub):
                    found.add(sub)
    small = sorted(f for f in found if (repo / f).stat().st_size <= MAX_LOCAL_FILE)
    if skipped is not None:
        skipped.extend(sorted(found - set(small)))
    return small


def archive_name(now: datetime) -> str:
    return f"{ARCHIVE_PREFIX}{now.astimezone(UTC).strftime('%Y%m%dT%H%M%SZ')}{ARCHIVE_SUFFIX}"


def gpg_encrypt_argv(
    gpg: str, source: Path, target: Path, passphrase_file: str | None
) -> list[str]:
    argv = [gpg, "--yes", "--symmetric", *GPG_ARGS, "--compress-algo", "none"]
    if passphrase_file:
        argv += ["--batch", "--pinentry-mode", "loopback", "--passphrase-file", passphrase_file]
    return [*argv, "--output", str(target), str(source)]


def gpg_decrypt_argv(
    gpg: str, source: Path, target: Path, passphrase_file: str | None
) -> list[str]:
    argv = [gpg, "--yes", "--decrypt"]
    if passphrase_file:
        argv += ["--batch", "--pinentry-mode", "loopback", "--passphrase-file", passphrase_file]
    return [*argv, "--output", str(target), str(source)]


def build_manifest(stage: Path, meta: dict[str, Any]) -> dict[str, Any]:
    """Names, sizes and SHA-256 of every file under `stage`, plus counts and versions."""
    files: dict[str, dict[str, Any]] = {}
    for item in sorted(stage.rglob("*")):
        if item.is_file() and item.name != "MANIFEST.json":
            rel = item.relative_to(stage).as_posix()
            files[rel] = {"size": item.stat().st_size, "sha256": sha256_file(item)}
    return {"format": 1, **meta, "files": files}


def verify_hashes(stage: Path, manifest: dict[str, Any]) -> list[str]:
    """Problems found (empty list = every file is present and its SHA-256 matches)."""
    problems: list[str] = []
    expected: dict[str, dict[str, Any]] = manifest.get("files", {})
    for rel, info in expected.items():
        if not is_safe_rel(rel):
            problems.append(f"unsafe path in manifest: {rel}")
            continue
        path = stage / rel
        if not path.is_file():
            problems.append(f"missing: {rel}")
        elif sha256_file(path) != info["sha256"]:
            problems.append(f"checksum differs: {rel}")
    for item in stage.rglob("*"):
        rel = item.relative_to(stage).as_posix()
        if item.is_file() and rel != "MANIFEST.json" and rel not in expected:
            problems.append(f"not in manifest: {rel}")
    return problems


def problem_summary(problems: Sequence[str]) -> str:
    """Counts and top-level folders only: never file or table names (they can be sensitive)."""
    tops: dict[str, int] = {}
    for problem in problems:
        _, _, rel = problem.partition(": ")
        top = rel.replace("\\", "/").split("/")[0] if "/" in rel else "other"
        tops[top] = tops.get(top, 0) + 1
    return ", ".join(f"{top}: {n}" for top, n in sorted(tops.items()))


def compare_counts(expected: dict[str, int], actual: dict[str, int]) -> list[str]:
    problems = [
        f"{table}: expected {count}, found {actual.get(table, 'none')}"
        for table, count in sorted(expected.items())
        if actual.get(table) != count
    ]
    problems += [f"{t}: not in the backup" for t in sorted(set(actual) - set(expected))]
    return problems


def split_file(path: Path, limit: int = PART_LIMIT) -> list[Path]:
    """Cut `path` into `<name>.part001`, `.part002` ... and remove the original."""
    parts: list[Path] = []
    with path.open("rb") as source:
        index = 1
        while chunk := source.read(limit):
            part = path.with_name(f"{path.name}.part{index:03d}")
            part.write_bytes(chunk)
            parts.append(part)
            index += 1
    path.unlink()
    return parts


def find_parts(archive: Path) -> list[Path]:
    """The numbered parts that belong to `archive` (a `.gpg` path or one `.partNNN` path)."""
    base = re.sub(r"\.part\d{3}$", "", archive.name)
    return sorted(archive.parent.glob(f"{glob_escape(base)}.part[0-9][0-9][0-9]"))


def glob_escape(text: str) -> str:
    return re.sub(r"([\[\]*?])", r"[\1]", text)


def join_parts(parts: Sequence[Path], target: Path) -> Path:
    with target.open("wb") as out:
        for part in parts:
            with part.open("rb") as handle:
                shutil.copyfileobj(handle, out)
    return target


def resolve_archive(archive: Path, work: Path) -> Path:
    """The single `.gpg` file to decrypt: the archive itself, or its parts joined in `work`."""
    parts = find_parts(archive)
    if archive.is_file() and not re.search(r"\.part\d{3}$", archive.name):
        return archive
    if not parts:
        raise PackError("archive not found")
    base = re.sub(r"\.part\d{3}$", "", archive.name)
    return join_parts(parts, work / base)


def archive_groups(folder: Path) -> dict[str, list[Path]]:
    """Archives in `folder` by base name (a whole file, or its parts)."""
    groups: dict[str, list[Path]] = {}
    for item in folder.iterdir():
        name = re.sub(r"\.part\d{3}$", "", item.name)
        if name.startswith(ARCHIVE_PREFIX) and name.endswith(ARCHIVE_SUFFIX):
            groups.setdefault(name, []).append(item)
    return groups


def prune_archives(folder: Path, keep: int = KEEP_NEWEST) -> list[str]:
    """Delete all but the newest `keep` archives (names sort by their UTC timestamp)."""
    groups = archive_groups(folder)
    removed: list[str] = []
    for name in sorted(groups)[: max(0, len(groups) - keep)]:
        for item in groups[name]:
            item.unlink()
        removed.append(name)
    return removed


def repo_slug(url: str) -> str | None:
    """`owner/name` from a GitHub https or ssh URL, else None."""
    match = re.match(
        r"^(?:https://(?:[^@/]+@)?github\.com/|git@github\.com:|ssh://git@github\.com/)"
        r"([\w.-]+)/([\w.-]+?)(?:\.git)?/?$",
        url.strip(),
    )
    return f"{match.group(1)}/{match.group(2)}" if match else None


def remote_urls(clone: Path, runner: Runner) -> list[str]:
    """Every fetch and push URL of `origin` (a push URL can differ from the fetch URL)."""
    urls: list[str] = []
    for flags in (["--all"], ["--push", "--all"]):
        out = runner(["git", "-C", str(clone), "remote", "get-url", *flags, "origin"])
        urls += [line.strip() for line in out.splitlines() if line.strip()]
    if not urls:
        raise PackError("refusing to push: the clone has no origin remote")
    return sorted(set(urls))


def check_remotes_allowed(clone: Path, runner: Runner) -> str:
    """check_push_allowed for every fetch and push URL; all must be the same private repo."""
    slugs = {check_push_allowed(url, runner) for url in remote_urls(clone, runner)}
    if len(slugs) != 1:
        raise PackError("refusing to push: fetch and push URLs point at different repositories")
    return slugs.pop()


def check_push_allowed(origin_url: str, runner: Runner) -> str:
    """Return the repo slug if it is a PRIVATE repo other than the public one, else raise."""
    slug = repo_slug(origin_url)
    if slug is None:
        raise PackError("refusing to push: the remote is not a GitHub repository I recognise")
    if slug.lower() == PUBLIC_REPO.lower():
        raise PackError("refusing to push: that is the PUBLIC repository")
    try:
        info = json.loads(runner(["gh", "repo", "view", slug, "--json", "visibility"]))
    except (PackError, ValueError) as error:
        raise PackError("refusing to push: could not confirm the repository is private") from error
    if str(info.get("visibility", "")).upper() != "PRIVATE":
        raise PackError("refusing to push: the repository is not PRIVATE")
    return slug


def safe_name(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9]", "-", text)


def claude_memory_dir(repo: Path, home: Path | None = None) -> Path:
    """Where Claude Code keeps this repo's memory: ~/.claude/projects/<sanitised path>/memory."""
    projects = (home or Path.home()) / ".claude" / "projects"
    wanted = safe_name(str(repo.resolve()))
    if projects.is_dir():
        for item in projects.iterdir():
            if item.name.lower() == wanted.lower():
                return item / "memory"
    return projects / (wanted[:1].lower() + wanted[1:]) / "memory"


ROLE_LINE = re.compile(r'^(?:CREATE|ALTER) ROLE ("[^"]+"|\S+?)(?:;|\s)')


def filter_role_statements(globals_sql: str, existing: set[str]) -> list[str]:
    """Role statements from `pg_dumpall --globals-only` for roles that do not exist yet."""
    keep: list[str] = []
    for line in globals_sql.splitlines():
        match = ROLE_LINE.match(line)
        if match and match.group(1).strip('"') not in existing:
            keep.append(line)
    return keep


# ---------------------------------------------------------------------------------------------
# Running tools (argv lists only, never a shell)
# ---------------------------------------------------------------------------------------------


def tool_env() -> dict[str, str]:
    return {**os.environ, "MSYS_NO_PATHCONV": "1", "MSYS2_ARG_CONV_EXCL": "*"}


def run(
    argv: Sequence[str],
    *,
    cwd: Path | None = None,
    stdin: BinaryIO | None = None,
    stdout: BinaryIO | None = None,
    allow_fail: bool = False,
) -> subprocess.CompletedProcess[bytes]:
    """Run one tool. Output is captured; failures name the tool and exit code only."""
    done = subprocess.run(  # noqa: S603 (argv list built here, no shell)
        list(argv),
        cwd=cwd,
        stdin=stdin,
        stdout=stdout if stdout is not None else subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=tool_env(),
        check=False,
    )
    if done.returncode != 0 and not allow_fail:
        raise PackError(
            f"{Path(argv[0]).stem} {argv[1] if len(argv) > 1 else ''} failed"
            f" (exit {done.returncode})"
        )
    return done


def default_runner(argv: Sequence[str]) -> str:
    return run(argv).stdout.decode("utf-8", "replace")


def find_gpg() -> str:
    found = shutil.which("gpg")
    if found:
        return found
    for base in (os.environ.get("PROGRAMFILES"), os.environ.get("PROGRAMFILES(X86)")):
        if base:
            candidate = Path(base) / "Git" / "usr" / "bin" / "gpg.exe"
            if candidate.is_file():
                return str(candidate)
    raise PackError("gpg not found (it ships with Git for Windows: Git\\usr\\bin\\gpg.exe)")


def passphrase_file() -> str | None:
    value = os.environ.get(KEY_FILE_ENV)
    if value and not Path(value).is_file():
        raise PackError(f"{KEY_FILE_ENV} does not point to a file")
    if value and inside(Path(value), repo_root()):
        raise PackError(f"{KEY_FILE_ENV} points inside the repository: keep it outside")
    return value or None


def inside(path: Path, folder: Path) -> bool:
    return path.resolve().is_relative_to(folder.resolve())


def repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def private_tmp() -> Path:
    base = os.environ.get("ZYROX_PACK_TMP")
    path = Path(tempfile.mkdtemp(prefix="zyrox-pack-", dir=base))
    path.chmod(0o700)
    return path


def wipe(folder: Path) -> None:
    """Best effort: overwrite files with zeros, then delete the folder."""
    if not folder.exists():
        return
    for item in folder.rglob("*"):
        if item.is_file() and not item.is_symlink():
            try:
                size = item.stat().st_size
                with item.open("r+b") as handle:
                    left = size
                    while left > 0:
                        step = min(left, 1024 * 1024)
                        handle.write(b"\0" * step)
                        left -= step
                    handle.flush()
            except OSError:
                pass
    shutil.rmtree(folder, ignore_errors=True)


def step(text: str) -> None:
    print(f"==> {text}", flush=True)


def note(text: str) -> None:
    print(f"    {text}", flush=True)


# ---------------------------------------------------------------------------------------------
# Docker and Postgres
# ---------------------------------------------------------------------------------------------


def postgres_container(repo: Path) -> str:
    out = run(["docker", "compose", "ps", "-q", "postgres"], cwd=repo).stdout.decode().strip()
    if not out:
        raise PackError("the postgres container is not running (docker compose up -d)")
    return out.splitlines()[0]


def psql(cid: str, database: str, sql_text: str) -> str:
    argv = ["docker", "exec", cid, "psql", "-X", "-U", "postgres", "-d", database]
    argv += ["-v", "ON_ERROR_STOP=1", "-q", "-A", "-t", "-c", sql_text]
    return run(argv).stdout.decode("utf-8", "replace")


NON_SYSTEM_TABLES_SQL = (
    "select count(*) from information_schema.tables where table_type = 'BASE TABLE' "
    "and table_schema not in ('pg_catalog', 'information_schema')"
)
COUNT_SQL = (
    "select table_schema || '.' || table_name || '|' || "
    "(xpath('/row/c/text()', query_to_xml(format('select count(*) as c from %I.%I', "
    "table_schema, table_name), false, true, '')))[1]::text "
    "from information_schema.tables where table_type = 'BASE TABLE' "
    "and table_schema not in ('pg_catalog', 'information_schema') order by 1"
)


def parse_counts(text: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for line in text.splitlines():
        name, _, value = line.partition("|")
        if name and value.strip().isdigit():
            counts[name] = int(value)
    return counts


def database_names(cid: str) -> set[str]:
    return set(psql(cid, "postgres", "select datname from pg_database").split())


def table_counts(cid: str, database: str) -> dict[str, int]:
    return parse_counts(psql(cid, database, COUNT_SQL))


class SnapshotSession:
    """One psql session holding an exported snapshot, so dump and counts see the same moment."""

    def __init__(self, cid: str, database: str) -> None:
        argv = ["docker", "exec", "-i", cid, "psql", "-X", "-U", "postgres", "-d", database]
        argv += ["-q", "-A", "-t", "-v", "ON_ERROR_STOP=1"]
        self.proc = subprocess.Popen(  # noqa: S603 (argv list, no shell)
            argv,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=tool_env(),
            text=True,
        )
        self.timer = threading.Timer(600, self.proc.kill)
        self.timer.start()
        self._send(
            "begin isolation level repeatable read read only;\nselect pg_export_snapshot();\n"
        )
        self.snapshot = self._read_line().strip()
        if not re.fullmatch(r"[0-9A-Fa-f-]+", self.snapshot):
            self.close()
            raise PackError("could not open a database snapshot")

    def _send(self, text: str) -> None:
        if self.proc.stdin is None:
            raise PackError("the database session has no input")
        self.proc.stdin.write(text)
        self.proc.stdin.flush()

    def _read_line(self) -> str:
        if self.proc.stdout is None:
            raise PackError("the database session has no output")
        line = self.proc.stdout.readline()
        if not line:
            raise PackError("the database session ended early")
        return line

    def counts(self) -> dict[str, int]:
        self._send(COUNT_SQL + ";\nselect '--end--';\n")
        lines: list[str] = []
        while (line := self._read_line().rstrip("\n")) != "--end--":
            lines.append(line)
        return parse_counts("\n".join(lines))

    def close(self) -> None:
        self.timer.cancel()
        try:
            if self.proc.stdin and not self.proc.stdin.closed:
                self.proc.stdin.close()
            self.proc.wait(timeout=20)
        except (subprocess.TimeoutExpired, OSError):
            self.proc.kill()
        if self.proc.stdout:
            self.proc.stdout.close()


def dump_database(cid: str, database: str, target: Path, snapshot: str) -> None:
    argv = ["docker", "exec", cid, "pg_dump", "-U", "postgres", "-Fc", f"--snapshot={snapshot}"]
    with target.open("wb") as handle:
        run([*argv, database], stdout=handle)


def drop_database(cid: str, database: str) -> None:
    psql(cid, "postgres", f'drop database if exists "{database}" with (force)')


def restore_database(cid: str, database: str, dump: Path) -> int:
    """Create `database` empty and load the dump. Returns the number of tolerated error lines."""
    drop_database(cid, database)
    psql(cid, "postgres", f'create database "{database}"')
    with dump.open("rb") as handle:
        done = run(
            ["docker", "exec", "-i", cid, "pg_restore", "-U", "postgres", "-d", database],
            stdin=handle,
            allow_fail=True,
        )
    errors = [ln for ln in done.stderr.decode("utf-8", "replace").splitlines() if "error:" in ln]
    return len(errors)


def helper_image(repo: Path) -> str:
    images = run(["docker", "compose", "config", "--images"], cwd=repo).stdout.decode().split()
    image = next((i for i in images if "alpine" in i), "alpine:3")
    if run(["docker", "image", "inspect", image], allow_fail=True).returncode != 0:
        run(["docker", "pull", image])
    return image


def s3_args(repo: Path) -> list[str]:
    return ["docker", "run", "--rm", "--entrypoint", "tar", "-v", f"{S3_VOLUME}:/data"]


def count_tar_files(path: Path) -> int:
    with tarfile.open(path) as archive:
        return sum(1 for m in archive if m.isfile())


def git_head(repo: Path) -> str:
    return run(["git", "rev-parse", "HEAD"], cwd=repo, allow_fail=True).stdout.decode().strip()


def tool_versions(repo: Path) -> dict[str, str]:
    versions = {"python": platform.python_version(), "platform": platform.platform()}
    for name, argv in (
        ("docker", ["docker", "--version"]),
        ("git", ["git", "--version"]),
        ("gpg", [find_gpg(), "--version"]),
        ("ollama", ["ollama", "--version"]),
    ):
        try:
            text = run(argv, cwd=repo, allow_fail=True).stdout.decode("utf-8", "replace")
        except OSError:
            text = ""
        versions[name] = (text.splitlines() or [""])[0].strip()
    return versions


def ollama_models() -> list[str]:
    try:
        out = run(["ollama", "list"], allow_fail=True).stdout.decode("utf-8", "replace")
    except OSError:
        return []
    return [line.split()[0] for line in out.splitlines()[1:] if line.strip()]


def image_digests(repo: Path) -> dict[str, str]:
    result: dict[str, str] = {}
    images = run(["docker", "compose", "config", "--images"], cwd=repo).stdout.decode().split()
    for image in images:
        fmt = "{{if .RepoDigests}}{{index .RepoDigests 0}}{{else}}{{.Id}}{{end}}"
        done = run(["docker", "image", "inspect", "--format", fmt, image], allow_fail=True)
        result[image] = done.stdout.decode().strip() or "not pulled"
    return result


# ---------------------------------------------------------------------------------------------
# Git bundle (keeps unpushed branches and every stash entry)
# ---------------------------------------------------------------------------------------------

STASH_REF = "refs/zyrox-backup/stash-"


def make_bundle(repo: Path, target: Path) -> int:
    """`git bundle create --all` plus temporary refs so every stash is kept. Returns the count."""
    shas = run(["git", "stash", "list", "--format=%H"], cwd=repo).stdout.decode().split()
    made: list[str] = []
    try:
        for index, sha in enumerate(reversed(shas)):  # oldest first
            ref = f"{STASH_REF}{index:03d}"
            run(["git", "update-ref", ref, sha], cwd=repo)
            made.append(ref)
        run(["git", "bundle", "create", str(target), "--all"], cwd=repo)
    finally:
        for ref in made:
            run(["git", "update-ref", "-d", ref], cwd=repo, allow_fail=True)
    return len(shas)


def restore_bundle(repo: Path, bundle: Path) -> tuple[int, int]:
    """Fetch the bundle into refs/bundle/*, create missing local branches, re-store stashes."""
    if not (repo / ".git").exists():
        raise PackError("the repo folder is not a git clone")
    run(["git", "bundle", "verify", str(bundle)], cwd=repo)
    refspecs = ["+refs/heads/*:refs/bundle/heads/*", "+refs/zyrox-backup/*:refs/bundle/stash/*"]
    run(["git", "fetch", "--quiet", str(bundle), *refspecs], cwd=repo, allow_fail=True)
    heads = (
        run(
            [
                "git",
                "for-each-ref",
                "--format=%(refname:strip=3) %(objectname)",
                "refs/bundle/heads",
            ],
            cwd=repo,
        )
        .stdout.decode()
        .splitlines()
    )
    created = 0
    for line in heads:
        name, _, sha = line.partition(" ")
        have = run(
            ["git", "rev-parse", "--verify", "-q", f"refs/heads/{name}"], cwd=repo, allow_fail=True
        )
        if have.returncode != 0:
            run(["git", "branch", name, sha], cwd=repo)
            created += 1
    stored = 0
    existing = run(["git", "stash", "list"], cwd=repo).stdout.decode().strip()
    if not existing:
        refs = (
            run(
                [
                    "git",
                    "for-each-ref",
                    "--sort=refname",
                    "--format=%(objectname)",
                    "refs/bundle/stash",
                ],
                cwd=repo,
            )
            .stdout.decode()
            .split()
        )
        for sha in refs:
            run(["git", "stash", "store", "-m", "restored from laptop backup", sha], cwd=repo)
            stored += 1
    return created, stored


# ---------------------------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------------------------


def discover_local(repo: Path, skipped: list[str] | None = None) -> list[str]:
    status = run(["git", "status", "--porcelain", "-z", "--ignored"], cwd=repo, allow_fail=True)
    candidates = parse_status_paths(status.stdout) + [k for k in KNOWN_LOCAL if (repo / k).exists()]
    return expand_files(repo, select_local_paths(candidates), skipped)


def cmd_backup(args: argparse.Namespace) -> int:
    repo = Path(args.repo).resolve() if args.repo else repo_root()
    out = Path(args.out).resolve()
    gpg = find_gpg()
    phrase = passphrase_file()
    skipped: list[str] = []
    local = discover_local(repo, skipped)
    memory = claude_memory_dir(repo)
    memory_files = sorted(p for p in memory.rglob("*") if p.is_file()) if memory.is_dir() else []
    step("Plan")
    note(f"databases: {', '.join(DATABASES)} (pg_dump -Fc, same moment as the row counts)")
    note(f"object store volume: {S3_VOLUME}")
    note(f"local-only files: {len(local)} (skipped for size over 200 MB: {len(skipped)})")
    note(f"Claude memory files: {len(memory_files)}")
    note("git bundle of the local repo (all branches and stashes)")
    if args.dry_run:
        step("Dry run: nothing was written")
        return 0
    if args.push_to:
        check_remotes_allowed(Path(args.push_to), default_runner)  # fail early
    cid = postgres_container(repo)
    if run(["docker", "volume", "inspect", S3_VOLUME], allow_fail=True).returncode != 0:
        raise PackError(f"docker volume {S3_VOLUME} is missing: refusing to make an empty backup")
    out.mkdir(parents=True, exist_ok=True)
    now = datetime.now(UTC)
    work = private_tmp()
    try:
        stage = work / "stage"
        (stage / "db").mkdir(parents=True)
        counts: dict[str, dict[str, int]] = {}
        for database in DATABASES:
            step(f"Dumping database {database}")
            session = SnapshotSession(cid, database)
            try:
                dump_database(cid, database, stage / "db" / f"{database}.dump", session.snapshot)
                counts[database] = session.counts()
            finally:
                session.close()
            note(f"{len(counts[database])} tables")
        step("Saving database roles")
        globals_sql = run(
            ["docker", "exec", cid, "pg_dumpall", "-U", "postgres", "--globals-only"]
        ).stdout
        (stage / "db" / "globals.sql").write_bytes(globals_sql)
        step("Saving the object store volume")
        (stage / "s3").mkdir()
        image = helper_image(repo)
        with (stage / "s3" / f"{S3_VOLUME}.tar").open("wb") as handle:
            run([*s3_args(repo), image, "-cf", "-", "-C", "/data", "."], stdout=handle)
        objects = count_tar_files(stage / "s3" / f"{S3_VOLUME}.tar")
        note(f"{objects} objects")
        step("Copying local-only files")
        for rel in local:
            dest = stage / "files" / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(repo / rel, dest)
        note(f"{len(local)} files")
        if memory_files:
            step("Copying Claude memory")
            for item in memory_files:
                dest = stage / "claude-memory" / item.relative_to(memory).as_posix()
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(item, dest)
        step("Bundling the git repository")
        stashes = make_bundle(repo, stage / "repo.bundle")
        note(f"{stashes} stash entries kept")
        step("Writing MANIFEST.json")
        meta = {
            "created_utc": now.isoformat(),
            "git_head": git_head(repo),
            "tools": tool_versions(repo),
            "ollama_models": ollama_models(),
            "docker_images": image_digests(repo),
            "counts": {
                "tables": counts,
                "s3_objects": objects,
                "stashes": stashes,
                "local_files": len(local),
                "memory_files": len(memory_files),
            },
        }
        manifest = build_manifest(stage, meta)
        (stage / "MANIFEST.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")
        step("Packing and encrypting (gpg asks for the passphrase if no file is set)")
        tarball = work / "backup.tar.gz"
        with tarfile.open(tarball, "w:gz") as archive:
            for item in sorted(stage.rglob("*")):
                archive.add(item, arcname=item.relative_to(stage).as_posix(), recursive=False)
        target = out / archive_name(now)
        run(gpg_encrypt_argv(gpg, tarball, target, phrase))
    finally:
        wipe(work)
    if args.push_to:
        step("Verifying the new archive BEFORE anything is pushed or pruned")
        verify_archive(target, repo)
    size = target.stat().st_size
    files: list[Path] = [target]
    if size > PART_LIMIT:
        step(f"Archive is {size // (1024 * 1024)} MB: splitting into 90 MB parts (limit 100 MB)")
        files = split_file(target)
        note(f"{len(files)} parts")
    print(f"ARCHIVE {files[0]}")
    if args.push_to:
        push_archive(files, Path(args.push_to), now)
    return 0


def push_archive(files: Sequence[Path], clone: Path, now: datetime) -> None:
    """Copy into the PRIVATE backup clone, keep the newest 3, commit and push the branch."""
    step("Checking the backup repository is private")
    slug = check_remotes_allowed(clone, default_runner)
    note(f"{slug}: PRIVATE")
    for item in files:
        shutil.copy2(item, clone / item.name)
    removed = prune_archives(clone)
    note(f"older archives removed: {len(removed)}")
    if run(["git", "rev-parse", "--verify", "-q", "HEAD"], cwd=clone, allow_fail=True).returncode:
        run(["git", "checkout", "-B", "main"], cwd=clone)
    run(["git", "add", "--all", "--", "."], cwd=clone)
    stamp = now.strftime("%Y%m%dT%H%M%SZ")
    run(["git", "commit", "-m", f"backup: encrypted archive {stamp}"], cwd=clone)
    step("Pushing to the private backup repository")
    run(["git", "push", "-u", "origin", "HEAD"], cwd=clone)


def open_archive(archive: Path, work: Path) -> tuple[Path, dict[str, Any]]:
    """Decrypt into `work/x`, check every SHA-256, return (folder, manifest)."""
    gpg = find_gpg()
    phrase = passphrase_file()
    step("Decrypting")
    single = resolve_archive(archive, work)
    tarball = work / "backup.tar.gz"
    run(gpg_decrypt_argv(gpg, single, tarball, phrase))
    stage = work / "x"
    stage.mkdir()
    with tarfile.open(tarball) as bundle:
        for member in bundle:
            if not is_safe_rel(member.name) or not (member.isfile() or member.isdir()):
                raise PackError("the archive holds an unexpected entry")
            bundle.extract(member, stage, filter="data")
    tarball.unlink()
    manifest: dict[str, Any] = json.loads((stage / "MANIFEST.json").read_text(encoding="utf-8"))
    step("Checking SHA-256 of every file")
    problems = verify_hashes(stage, manifest)
    if problems:
        note(f"problems by folder: {problem_summary(problems)}")
        raise PackError(f"{len(problems)} files failed the checksum check")
    note(f"{len(manifest['files'])} files OK")
    return stage, manifest


def print_counts(manifest: dict[str, Any]) -> None:
    counts = manifest.get("counts", {})
    for database, tables in counts.get("tables", {}).items():
        note(f"{database}: {len(tables)} tables, {sum(tables.values())} rows")
    note(f"object store: {counts.get('s3_objects', 0)} objects")
    note(f"local files: {counts.get('local_files', 0)}, stash entries: {counts.get('stashes', 0)}")
    note(f"git head at backup: {str(manifest.get('git_head', ''))[:12]}")


def verify_archive(archive: Path, repo: Path) -> None:
    """Decrypt, check SHA-256 and test-restore `platform` into the scratch database."""
    work = private_tmp()
    try:
        stage, manifest = open_archive(archive, work)
        print_counts(manifest)
        cid = postgres_container(repo)
        step(f"Restoring into scratch database {SCRATCH_DB}")
        try:
            errors = restore_database(cid, SCRATCH_DB, stage / "db" / "platform.dump")
            note(f"tolerated restore error lines: {errors}")
            actual = table_counts(cid, SCRATCH_DB)
        finally:
            drop_database(cid, SCRATCH_DB)
        problems = compare_counts(manifest["counts"]["tables"]["platform"], actual)
        if problems:
            raise PackError(f"{len(problems)} tables differ from the manifest")
        note(f"{len(actual)} tables match the manifest row counts; scratch database dropped")
    finally:
        wipe(work)


def cmd_verify(args: argparse.Namespace) -> int:
    repo = Path(args.repo).resolve() if args.repo else repo_root()
    archive = Path(args.archive).resolve()
    if args.dry_run:
        step(f"Dry run: would decrypt {archive.name}, check SHA-256, restore into {SCRATCH_DB},")
        note("compare row counts, then drop the scratch database and delete the temp folder")
        return 0
    verify_archive(archive, repo)
    step("VERIFY OK")
    return 0


def compose_up(repo: Path, *services: str) -> None:
    run(["docker", "compose", "up", "-d", "--wait", *services], cwd=repo)


def cmd_restore(args: argparse.Namespace) -> int:
    repo = Path(args.repo).resolve()
    archive = Path(args.archive).resolve()
    if not repo.is_dir():
        raise PackError("--repo folder does not exist")
    work = private_tmp()
    try:
        stage, manifest = open_archive(archive, work)
        print_counts(manifest)
        print("OLLAMA_MODELS " + ",".join(manifest.get("ollama_models", [])), flush=True)
        dry = bool(args.dry_run)
        tag = "would " if dry else ""
        step("Local-only files")
        written = skipped = 0
        for rel in manifest["files"]:
            if not rel.startswith("files/"):
                continue
            target_rel = rel[len("files/") :]
            dest = repo / target_rel
            if dest.exists() and not args.force:
                skipped += 1
                continue
            written += 1
            if not dry:
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(stage / rel, dest)
        note(f"{tag}write {written}, already present (kept) {skipped}")
        restore_memory(stage, manifest, repo, dry, bool(args.force))
        restore_data(repo, stage, manifest, dry, bool(args.force))
        step("Git repository")
        if (repo / ".git").exists() and not dry:
            made, stored = restore_bundle(repo, stage / "repo.bundle")
            note(f"branches created {made}, stash entries restored {stored}")
        else:
            note(f"{tag}fetch branches and stashes from the bundle (needs a git clone in --repo)")
    finally:
        wipe(work)
    step("RESTORE OK" if not args.dry_run else "DRY RUN OK: nothing was changed")
    return 0


def restore_memory(
    stage: Path, manifest: dict[str, Any], repo: Path, dry: bool, force: bool
) -> None:
    step("Claude memory")
    names = [r for r in manifest["files"] if r.startswith("claude-memory/")]
    if not names:
        note("none in the backup")
        return
    memory = claude_memory_dir(repo)
    written = 0
    for rel in names:
        dest = memory / rel[len("claude-memory/") :]
        if dest.exists() and not force:
            continue
        written += 1
        if not dry:
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(stage / rel, dest)
    note(f"{'would write' if dry else 'wrote'} {written} of {len(names)} files")


def restore_data(repo: Path, stage: Path, manifest: dict[str, Any], dry: bool, force: bool) -> None:
    step("Database and object store")
    if dry:
        try:
            cid = postgres_container(repo)
        except PackError:
            note("postgres is not running: it would be started with docker compose")
            return
        for database in DATABASES:
            note(f"{database}: would restore (database present: {database in database_names(cid)})")
        return
    compose_up(repo, "postgres")
    cid = postgres_container(repo)
    existing = set(psql(cid, "postgres", "select rolname from pg_roles").split())
    sql_lines = filter_role_statements(
        (stage / "db" / "globals.sql").read_text(encoding="utf-8", errors="replace"), existing
    )
    if sql_lines:
        _psql_script(cid, "\n".join(sql_lines) + "\n")
    note(f"roles created: {len({m.group(1) for ln in sql_lines if (m := ROLE_LINE.match(ln))})}")
    for database in DATABASES:
        expected = manifest["counts"]["tables"][database]
        tables = 0
        if database in database_names(cid):
            tables = int(
                psql(
                    cid,
                    database,
                    NON_SYSTEM_TABLES_SQL,
                ).strip()
                or 0
            )
        if tables and not force:
            actual = table_counts(cid, database)
            differing = compare_counts(expected, actual)
            if differing:
                raise PackError(
                    f"{database} already has data that differs from the backup "
                    f"({len(differing)} tables differ); rerun with --force to replace it"
                )
            note(f"{database}: already restored ({tables} tables match the backup), kept")
            continue
        errors = restore_database(cid, database, stage / "db" / f"{database}.dump")
        problems = compare_counts(expected, table_counts(cid, database))
        if problems:
            raise PackError(f"{database}: {len(problems)} tables differ from the manifest")
        note(
            f"{database}: restored, {len(expected)} tables match (tolerated error lines: {errors})"
        )
    restore_s3(repo, stage, force, int(manifest["counts"]["s3_objects"]))


def _psql_script(cid: str, script: str) -> None:
    argv = ["docker", "exec", "-i", cid, "psql", "-X", "-U", "postgres", "-d", "postgres", "-q"]
    done = subprocess.run(  # noqa: S603 (argv list, no shell)
        argv, input=script.encode(), capture_output=True, env=tool_env(), check=False
    )
    if done.returncode != 0:
        raise PackError(f"creating roles failed (exit {done.returncode})")


def restore_s3(repo: Path, stage: Path, force: bool, expected_objects: int) -> None:
    image = helper_image(repo)
    run(["docker", "compose", "stop", "s3"], cwd=repo, allow_fail=True)
    listing = (
        run(
            [
                "docker",
                "run",
                "--rm",
                "--entrypoint",
                "ls",
                "-v",
                f"{S3_VOLUME}:/data",
                image,
                "-A",
                "/data",
            ]
        )
        .stdout.decode()
        .split()
    )
    if listing and not force:
        note(f"object store: volume already has data ({len(listing)} entries), kept (use --force)")
    else:
        with (stage / "s3" / f"{S3_VOLUME}.tar").open("rb") as handle:
            argv = [
                "docker",
                "run",
                "--rm",
                "-i",
                "--entrypoint",
                "tar",
                "-v",
                f"{S3_VOLUME}:/data",
            ]
            run([*argv, image, "-xf", "-", "-C", "/data"], stdin=handle)
        found = int(
            run(
                [
                    "docker",
                    "run",
                    "--rm",
                    "--entrypoint",
                    "sh",
                    "-v",
                    f"{S3_VOLUME}:/data",
                    image,
                    "-c",
                    "find /data -type f | wc -l",
                ]
            )
            .stdout.decode()
            .strip()
            or 0
        )
        if found != expected_objects:
            raise PackError(f"object store: {found} files restored, backup had {expected_objects}")
        note(f"object store: restored ({found} objects match the backup)")
    compose_up(repo)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Back up and restore this laptop's local state.")
    sub = parser.add_subparsers(dest="command", required=True)
    backup = sub.add_parser("backup", help="make one encrypted archive")
    backup.add_argument("--out", required=True)
    backup.add_argument("--push-to", help="clone of the PRIVATE backup repository")
    backup.add_argument("--repo", help="repo folder (default: this one)")
    backup.add_argument("--dry-run", action="store_true")
    check = sub.add_parser("verify", help="decrypt, check checksums and row counts")
    check.add_argument("archive")
    check.add_argument("--repo", help="repo folder with docker-compose.yml (default: this one)")
    check.add_argument("--dry-run", action="store_true")
    restore = sub.add_parser("restore", help="restore onto a new laptop")
    restore.add_argument("archive")
    restore.add_argument("--repo", required=True)
    restore.add_argument("--force", action="store_true", help="overwrite what already exists")
    restore.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    handlers = {"backup": cmd_backup, "verify": cmd_verify, "restore": cmd_restore}
    try:
        return handlers[args.command](args)
    except PackError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    except (OSError, ValueError, KeyError, tarfile.TarError) as error:
        print(
            f"ERROR: {type(error).__name__} (details hidden: they could contain data)",
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    sys.exit(main())
