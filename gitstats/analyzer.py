"""Collect and analyze git history.

The subprocess boundary (`run_git_log`) is kept tiny; everything else is a pure
function over parsed data, so the analysis is unit-testable without a real repo.
"""

from __future__ import annotations

import re
import subprocess
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

# Sentinel that begins every commit record in our custom git-log format.
COMMIT_MARK = "__COMMIT__"

# Fields after the mark: full hash, author name, author email, ISO date.
LOG_FORMAT = f"{COMMIT_MARK}%n%H%n%an%n%ae%n%ad"


@dataclass
class FileChange:
    path: str
    added: int
    deleted: int


@dataclass
class Commit:
    sha: str
    author: str
    email: str
    date: datetime
    files: list[FileChange] = field(default_factory=list)

    @property
    def month(self) -> str:
        return self.date.strftime("%Y-%m")


class NotAGitRepository(RuntimeError):
    pass


def run_git_log(repo_path: str | Path) -> str:
    """Run `git log` with numstat in a parseable format. Raises if not a git repo."""
    repo = Path(repo_path)
    try:
        result = subprocess.run(
            [
                "git",
                # Emit non-ASCII paths verbatim (UTF-8) instead of octal-escaped
                # and double-quoted (git's default core.quotepath=true), which
                # would otherwise mangle any repo with e.g. accented filenames.
                "-c",
                "core.quotepath=false",
                "-C",
                str(repo),
                "log",
                "--numstat",
                "--date=iso-strict",
                f"--pretty=format:{LOG_FORMAT}",
            ],
            capture_output=True,
            text=True,
            check=True,
            encoding="utf-8",
            # Git doesn't guarantee UTF-8 output (i18n.commitencoding, or
            # metadata written under a non-UTF-8 locale, can produce invalid
            # UTF-8 byte sequences). Replace rather than raise so a decoding
            # oddity degrades to garbled characters instead of an unhandled
            # UnicodeDecodeError crashing the whole command.
            errors="replace",
        )
    except OSError as exc:
        # Covers both "git" missing from PATH (FileNotFoundError) and "git"
        # present but not invocable — e.g. permission denied, or blocked by
        # antivirus/EDR on Windows (PermissionError). Both are OSError
        # subclasses and neither is a subprocess.CalledProcessError (git never
        # actually ran).
        raise NotAGitRepository(f"Could not run git: {exc}") from exc
    except subprocess.CalledProcessError as exc:
        # `git -C <path> log` already fails with "not a git repository" on its
        # own (including from subdirectories, worktrees, and bare repos) — no
        # need for a separate pre-check, which only handled the standard
        # working-tree-root case and rejected everything else.
        raise NotAGitRepository(exc.stderr.strip() or "git log failed") from exc
    return result.stdout


def _parse_int(token: str) -> int:
    # numstat uses "-" for binary files; treat as 0 changed lines.
    return 0 if token == "-" else int(token)


def _parse_commit_date(raw: str) -> datetime:
    """Parse the `--date=iso-strict` timestamp on a commit's `%ad` line.

    Despite the option's name, git preserves the commit's ORIGINAL recorded UTC
    offset literally rather than always normalizing it to "+00:00" — a commit
    authored with a "Z" offset (common for CI/bot-authored commits, since
    that's what GitHub's API and many git libraries emit) round-trips through
    `--date=iso-strict` as e.g. "2024-01-01T00:00:00Z". `datetime.fromisoformat()`
    only accepts a trailing "Z" starting in Python 3.11, but this project
    declares `requires-python = ">=3.10"` — so parsing such a commit would
    raise ValueError on 3.10 despite the string being valid ISO-8601.
    """
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    return datetime.fromisoformat(raw)


_BRACE_RENAME_RE = re.compile(r"\{([^{}]*) => ([^{}]*)\}")


def _extract_rename_pair(path: str) -> tuple[str, str] | None:
    """If `path` is git's rename-diff notation, return (old_path, new_path).

    With rename detection on (git's default), numstat renders a renamed file's
    path as either "old.py => new.py" (no shared prefix) or the brace form
    "{old_sub => new_sub}/tail.py" (shared prefix/suffix). Returns None for an
    ordinary (non-renamed) path.

    Known, accepted limitation: git's raw numstat output has no escaping to
    distinguish genuine rename notation from a literal filename that
    coincidentally contains " => " or "{a => b}" (both valid on Linux/macOS).
    Such filenames are vanishingly rare in practice; disambiguating them would
    require a different, more structured git output mode (e.g. NUL-delimited
    raw renames), which is out of scope for this tool.
    """
    if "{" in path and "}" in path and " => " in path:
        old = _BRACE_RENAME_RE.sub(lambda m: m.group(1), path)
        new = _BRACE_RENAME_RE.sub(lambda m: m.group(2), path)
        return old, new
    if " => " in path:
        old, new = path.split(" => ", 1)
        return old, new
    return None


def _normalize_path(path: str) -> str:
    """Resolve git's rename-diff path notation to THIS row's rename target.

    This only resolves what a single numstat row says — the file's new name
    as of that one commit. A file renamed across MULTIPLE commits (a.py ->
    b.py -> c.py) needs the alias map `parse_git_log` builds separately to
    collapse all three into one canonical (final) name; left to this function
    alone, they'd show up as three distinct "files".
    """
    pair = _extract_rename_pair(path)
    return pair[1] if pair else path


def parse_git_log(output: str) -> list[Commit]:
    """Parse the output of `run_git_log` into a list of Commit objects (pure)."""
    lines = output.splitlines()

    # Pass 1: build a rename alias map so a file renamed across multiple
    # commits aggregates under one canonical (final) name instead of one
    # per historical name. git log emits newest-first, so by the time we
    # reach an OLDER rename ("a.py => b.py"), any MORE RECENT rename of its
    # target ("b.py => c.py") has already been recorded — resolving through
    # the alias map built so far always yields the truly final name in one
    # hop. This also makes the map naturally cycle-safe for a file renamed
    # back to a name it held earlier (a.py -> b.py -> a.py): each entry is
    # resolved against the map as it stands at that point, never re-visited,
    # so there's no chain to follow (and no way to loop) at lookup time.
    alias: dict[str, str] = {}

    def resolve_alias(name: str) -> str:
        return alias.get(name, name)

    for line in lines:
        parts = line.split("\t")
        if len(parts) != 3:
            continue
        pair = _extract_rename_pair(parts[2])
        if pair is None:
            continue
        old, new = pair
        alias[old] = resolve_alias(new)

    commits: list[Commit] = []
    i = 0
    n = len(lines)
    while i < n:
        if lines[i] != COMMIT_MARK:
            i += 1
            continue
        # Need 4 header lines after the mark.
        if i + 4 >= n:
            break
        sha = lines[i + 1]
        author = lines[i + 2]
        email = lines[i + 3]
        date = _parse_commit_date(lines[i + 4])
        commit = Commit(sha=sha, author=author, email=email, date=date)
        i += 5
        # numstat rows until the next mark or EOF.
        while i < n and lines[i] != COMMIT_MARK:
            row = lines[i]
            i += 1
            if not row.strip():
                continue
            parts = row.split("\t")
            if len(parts) != 3:
                continue
            added, deleted, path = parts
            commit.files.append(
                FileChange(
                    path=resolve_alias(_normalize_path(path)),
                    added=_parse_int(added),
                    deleted=_parse_int(deleted),
                )
            )
        commits.append(commit)
    return commits


def collect_commits(repo_path: str | Path) -> list[Commit]:
    """Convenience: run git log and parse it."""
    return parse_git_log(run_git_log(repo_path))


# ---------------------------------------------------------------------------
# Pure analysis functions over a list of commits
# ---------------------------------------------------------------------------

def commits_per_month(commits: list[Commit]) -> dict[str, int]:
    counter: Counter[str] = Counter(c.month for c in commits)
    return dict(sorted(counter.items()))


def top_authors(commits: list[Commit], limit: int = 5) -> list[tuple[str, int]]:
    counter: Counter[str] = Counter(c.author for c in commits)
    return counter.most_common(limit)


def file_type_breakdown(commits: list[Commit], limit: int = 8) -> list[tuple[str, int]]:
    """Lines changed (added + deleted) grouped by file extension."""
    totals: dict[str, int] = defaultdict(int)
    for commit in commits:
        for f in commit.files:
            suffix = Path(f.path).suffix.lower() or "(none)"
            totals[suffix] += f.added + f.deleted
    ordered = sorted(totals.items(), key=lambda kv: kv[1], reverse=True)
    return ordered[:limit]


def busiest_files(commits: list[Commit], limit: int = 5) -> list[tuple[str, int]]:
    """Files touched by the most commits."""
    counter: Counter[str] = Counter()
    for commit in commits:
        for f in commit.files:
            counter[f.path] += 1
    return counter.most_common(limit)


def summary(commits: list[Commit]) -> dict[str, object]:
    total_added = sum(f.added for c in commits for f in c.files)
    total_deleted = sum(f.deleted for c in commits for f in c.files)
    authors = {c.author for c in commits}
    dates = [c.date for c in commits]
    return {
        "commits": len(commits),
        "authors": len(authors),
        "lines_added": total_added,
        "lines_deleted": total_deleted,
        "first_commit": min(dates).date().isoformat() if dates else None,
        "last_commit": max(dates).date().isoformat() if dates else None,
    }
