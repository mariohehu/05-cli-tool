"""Tests for parsing and analysis — pure parsing + integration on a temp repo."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from gitstats.analyzer import (
    COMMIT_MARK,
    NotAGitRepository,
    busiest_files,
    collect_commits,
    commits_per_month,
    file_type_breakdown,
    parse_git_log,
    run_git_log,
    summary,
    top_authors,
)

SAMPLE = f"""{COMMIT_MARK}
aaa111
Alice
alice@example.com
2026-01-10T10:00:00+00:00
1\t0\tapp.py
2\t0\tREADME.md
{COMMIT_MARK}
bbb222
Bob
bob@example.com
2026-02-01T10:00:00+00:00
5\t3\tapp.py
-\t-\timage.png
"""


# ---- pure parser ----
def test_parse_git_log_counts_commits() -> None:
    commits = parse_git_log(SAMPLE)
    assert len(commits) == 2
    assert commits[0].author == "Alice"
    assert commits[0].sha == "aaa111"


def test_parse_handles_binary_files() -> None:
    commits = parse_git_log(SAMPLE)
    png = next(f for f in commits[1].files if f.path == "image.png")
    assert png.added == 0 and png.deleted == 0


def test_parse_empty_output() -> None:
    assert parse_git_log("") == []


def test_month_property() -> None:
    commits = parse_git_log(SAMPLE)
    assert commits[0].month == "2026-01"
    assert commits[1].month == "2026-02"


# ---- analysis functions ----
def test_commits_per_month_sorted() -> None:
    months = commits_per_month(parse_git_log(SAMPLE))
    assert months == {"2026-01": 1, "2026-02": 1}


def test_top_authors() -> None:
    commits = parse_git_log(SAMPLE + SAMPLE)  # double up → Alice x2, Bob x2
    authors = dict(top_authors(commits))
    assert authors["Alice"] == 2
    assert authors["Bob"] == 2


def test_file_type_breakdown() -> None:
    breakdown = dict(file_type_breakdown(parse_git_log(SAMPLE)))
    # app.py: (1+0)+(5+3)=9 ; README.md: 2 ; image.png: 0
    assert breakdown[".py"] == 9
    assert breakdown[".md"] == 2


def test_busiest_files() -> None:
    files = dict(busiest_files(parse_git_log(SAMPLE)))
    assert files["app.py"] == 2  # touched in both commits


def test_summary() -> None:
    s = summary(parse_git_log(SAMPLE))
    assert s["commits"] == 2
    assert s["authors"] == 2
    assert s["lines_added"] == 1 + 2 + 5
    assert s["first_commit"] == "2026-01-10"
    assert s["last_commit"] == "2026-02-01"


# ---- integration with a real temp repo ----
def test_collect_commits_on_real_repo(git_repo: Path) -> None:
    commits = collect_commits(git_repo)
    assert len(commits) == 3
    months = commits_per_month(commits)
    assert months == {"2026-01": 2, "2026-02": 1}
    authors = dict(top_authors(commits))
    assert authors["Alice"] == 2
    assert authors["Bob"] == 1


def test_not_a_git_repo(tmp_path: Path) -> None:
    with pytest.raises(NotAGitRepository):
        run_git_log(tmp_path)


# ---- rename normalization (pure parser) ----
def test_parse_normalizes_simple_rename() -> None:
    log = (
        f"{COMMIT_MARK}\n"
        "abc123\n"
        "Alice\n"
        "alice@example.com\n"
        "2026-01-01T00:00:00+00:00\n"
        "3\t1\told_name.py => new_name.py\n"
    )
    commits = parse_git_log(log)
    assert commits[0].files[0].path == "new_name.py"


def test_parse_normalizes_brace_rename() -> None:
    log = (
        f"{COMMIT_MARK}\n"
        "abc123\n"
        "Alice\n"
        "alice@example.com\n"
        "2026-01-01T00:00:00+00:00\n"
        "0\t0\t{old_sub => new_sub}/mod.py\n"
    )
    commits = parse_git_log(log)
    assert commits[0].files[0].path == "new_sub/mod.py"


def test_parse_git_log_handles_z_suffixed_commit_date() -> None:
    # git's `--date=iso-strict` preserves the commit's ORIGINALLY recorded UTC
    # offset literally rather than always normalizing to "+00:00" -- a commit
    # authored with a "Z" offset (common for CI/bot-authored commits) round-
    # trips as e.g. "...Z". `datetime.fromisoformat()` only accepts a
    # trailing "Z" from Python 3.11, but this project supports 3.10+.
    log = (
        f"{COMMIT_MARK}\n"
        "abc123\nAlice\nalice@example.com\n2026-01-01T00:00:00Z\n"
        "1\t0\tapp.py\n"
    )
    commits = parse_git_log(log)
    assert commits[0].date.isoformat() == "2026-01-01T00:00:00+00:00"


def test_busiest_files_unifies_a_multi_commit_rename_chain() -> None:
    # a.py (created) -> renamed to b.py -> renamed to c.py, across three
    # separate commits (newest first, matching real git log order). All
    # three FileChange entries must aggregate under the file's FINAL name
    # ("c.py"), not show up as three distinct files.
    log = (
        f"{COMMIT_MARK}\n"
        "c3\nAlice\nalice@example.com\n2026-01-03T00:00:00+00:00\n"
        "1\t1\tb.py => c.py\n"
        f"{COMMIT_MARK}\n"
        "c2\nAlice\nalice@example.com\n2026-01-02T00:00:00+00:00\n"
        "1\t1\ta.py => b.py\n"
        f"{COMMIT_MARK}\n"
        "c1\nAlice\nalice@example.com\n2026-01-01T00:00:00+00:00\n"
        "5\t0\ta.py\n"
    )
    commits = parse_git_log(log)
    assert [c.files[0].path for c in commits] == ["c.py", "c.py", "c.py"]
    assert dict(busiest_files(commits)) == {"c.py": 3}


def test_rename_chain_handles_a_name_reused_across_history() -> None:
    # a.py -> b.py -> a.py (renamed back to its original name). The alias map
    # is built by resolving eagerly against what's already known, so there's
    # no chain to follow (and no way to loop) at lookup time -- it must not
    # crash or leave stale entries, and every row must resolve to "a.py",
    # the name the file currently has as of the most recent commit.
    log = (
        f"{COMMIT_MARK}\n"
        "c3\nAlice\nalice@example.com\n2026-01-03T00:00:00+00:00\n"
        "1\t1\tb.py => a.py\n"
        f"{COMMIT_MARK}\n"
        "c2\nAlice\nalice@example.com\n2026-01-02T00:00:00+00:00\n"
        "1\t1\ta.py => b.py\n"
        f"{COMMIT_MARK}\n"
        "c1\nAlice\nalice@example.com\n2026-01-01T00:00:00+00:00\n"
        "5\t0\ta.py\n"
    )
    commits = parse_git_log(log)
    assert [c.files[0].path for c in commits] == ["a.py", "a.py", "a.py"]


def test_busiest_files_uses_normalized_name_for_renamed_file() -> None:
    # Without normalization, this commit's file would show up in output as the
    # mangled literal string "old.py => new.py" instead of the current path.
    log = (
        f"{COMMIT_MARK}\n"
        "a\nAlice\nalice@example.com\n2026-01-01T00:00:00+00:00\n"
        "3\t1\told.py => new.py\n"
    )
    files = dict(busiest_files(parse_git_log(log)))
    assert files == {"new.py": 1}
    assert "old.py => new.py" not in files


# ---- integration with a real temp repo ----
def test_collect_commits_from_subdirectory(git_repo: Path) -> None:
    # Running from any subdirectory of the working tree (a very common way to
    # invoke a CLI) must work exactly like running from the repo root — git
    # itself resolves the enclosing repository via `-C`.
    subdir = git_repo / "some" / "nested" / "dir"
    subdir.mkdir(parents=True)
    commits = collect_commits(subdir)
    assert len(commits) == 3


def test_bare_repo_is_supported(tmp_path: Path) -> None:
    env = {
        **os.environ,
        "GIT_CONFIG_GLOBAL": str(tmp_path / "gitconfig_bare"),
        "GIT_CONFIG_SYSTEM": os.devnull,
    }
    src = tmp_path / "src"
    src.mkdir()
    subprocess.run(
        ["git", "-c", "init.defaultBranch=main", "-C", str(src), "init", "-q"],
        check=True, env=env,
    )
    (src / "f.txt").write_text("hi\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(src), "add", "f.txt"], check=True, env=env)
    subprocess.run(
        [
            "git", "-c", "user.name=Test", "-c", "user.email=t@example.com",
            "-C", str(src), "commit", "-q", "-m", "init",
        ],
        check=True, env=env,
    )
    bare = tmp_path / "bare.git"
    subprocess.run(["git", "clone", "-q", "--bare", str(src), str(bare)], check=True, env=env)

    # A bare repo has no working tree and thus no ".git" subdirectory — the old
    # pre-check would have wrongly rejected it as "not a git repository" even
    # though it has real history.
    commits = collect_commits(bare)
    assert len(commits) == 1


def test_non_ascii_filenames_are_not_escaped(tmp_path: Path) -> None:
    repo = tmp_path / "unicode_repo"
    repo.mkdir()
    env = {
        **os.environ,
        "GIT_CONFIG_GLOBAL": str(tmp_path / "gitconfig_unicode"),
        "GIT_CONFIG_SYSTEM": os.devnull,
    }
    subprocess.run(
        ["git", "-c", "init.defaultBranch=main", "-C", str(repo), "init", "-q"],
        check=True, env=env,
    )
    fname = "café.py"
    (repo / fname).write_text("print('hi')\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", fname], check=True, env=env)
    subprocess.run(
        [
            "git", "-c", "user.name=Test", "-c", "user.email=t@example.com",
            "-C", str(repo), "commit", "-q", "-m", "add unicode file",
        ],
        check=True, env=env,
    )
    commits = collect_commits(repo)
    assert commits[0].files[0].path == fname


def test_non_utf8_git_output_does_not_crash(monkeypatch: pytest.MonkeyPatch) -> None:
    """Git doesn't guarantee UTF-8 output (e.g. i18n.commitencoding=latin1, or
    metadata written under a non-UTF-8 locale). run_git_log must decode with
    errors="replace" instead of letting a UnicodeDecodeError propagate as an
    unhandled crash."""

    def fake_run(cmd: object, **kwargs: object) -> subprocess.CompletedProcess:
        raw = b"\xff\xfe not valid utf-8"
        if kwargs.get("errors") == "replace":
            return subprocess.CompletedProcess(
                cmd, 0, stdout=raw.decode("utf-8", errors="replace"), stderr=""
            )
        # Without errors="replace", decoding raises exactly like the real
        # subprocess.run does when text=True hits invalid bytes.
        raw.decode("utf-8")
        raise AssertionError("unreachable")

    monkeypatch.setattr(subprocess, "run", fake_run)
    output = run_git_log(Path("."))
    assert "�" in output  # replacement character present, not a crash


def test_permission_error_running_git_is_caught(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """If git is on PATH but not invocable (permissions, AV/EDR block on
    Windows), subprocess raises PermissionError — a sibling of
    FileNotFoundError, not a CalledProcessError — which must also be
    converted to NotAGitRepository instead of surfacing as a raw traceback."""

    def raise_permission_error(*args: object, **kwargs: object) -> None:
        raise PermissionError("git binary is not executable")

    monkeypatch.setattr(subprocess, "run", raise_permission_error)
    with pytest.raises(NotAGitRepository):
        run_git_log(tmp_path)


def test_z_suffixed_author_date_from_real_git_does_not_crash(tmp_path: Path) -> None:
    # git's `--date=iso-strict` preserves the ORIGINAL recorded UTC offset
    # literally -- a commit authored with GIT_AUTHOR_DATE ending in "Z" (as
    # CI/bot tooling commonly records, since that's what GitHub's API uses)
    # round-trips through iso-strict as a literal "...Z" string, not
    # "+00:00". This must parse cleanly via the real subprocess boundary, not
    # just via the pure parser fed a hand-written "Z" string.
    repo = tmp_path / "repo"
    repo.mkdir()
    env = {
        **os.environ,
        "GIT_CONFIG_GLOBAL": str(tmp_path / "gitconfig_z"),
        "GIT_CONFIG_SYSTEM": os.devnull,
        "GIT_AUTHOR_DATE": "2024-01-01T00:00:00Z",
        "GIT_COMMITTER_DATE": "2024-01-01T00:00:00Z",
    }
    subprocess.run(
        ["git", "-c", "init.defaultBranch=main", "-C", str(repo), "init", "-q"],
        check=True, env=env,
    )
    (repo / "f.txt").write_text("hi\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "f.txt"], check=True, env=env)
    subprocess.run(
        [
            "git", "-c", "user.name=Test", "-c", "user.email=t@example.com",
            "-C", str(repo), "commit", "-q", "-m", "init",
        ],
        check=True, env=env,
    )

    commits = collect_commits(repo)
    assert len(commits) == 1
    assert commits[0].date.year == 2024


def test_normalize_path_known_limitation_literal_rename_syntax() -> None:
    """Documents a known, accepted limitation (see _normalize_path's
    docstring): a literal filename that coincidentally contains rename-arrow
    syntax gets misinterpreted as a rename. Disambiguating this would need a
    different git output mode and is out of scope for this tool."""
    from gitstats.analyzer import _normalize_path

    assert _normalize_path("report a => b.csv") == "b.csv"  # not the literal name
