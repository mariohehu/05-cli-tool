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


_BRACE_RENAME_RE = re.compile(r"\{([^{}]*) => ([^{}]*)\}")


def _normalize_path(path: str) -> str:
    """Resolve git's rename-diff path notation to the file's current path.

    With rename detection on (git's default), numstat renders a renamed file's
    path as either "old.py => new.py" (no shared prefix) or the brace form
    "{old_sub => new_sub}/tail.py" (shared prefix/suffix). Left unresolved, the
    literal string would be treated as a distinct "file", splitting the
    renamed file's history in two and showing a mangled name in the output.

    Known, accepted limitation: git's raw numstat output has no escaping to
    distinguish genuine rename notation from a literal filename that
    coincidentally contains " => " or "{a => b}" (both valid on Linux/macOS).
    Such filenames are vanishingly rare in practice; disambiguating them would
    require a different, more structured git output mode (e.g. NUL-delimited
    raw renames), which is out of scope for this tool.
    """
    if "{" in path and "}" in path and " => " in path:
        return _BRACE_RENAME_RE.sub(lambda m: m.group(2), path)
    if " => " in path:
        return path.split(" => ", 1)[1]
    return path


def parse_git_log(output: str) -> list[Commit]:
    """Parse the output of `run_git_log` into a list of Commit objects (pure)."""
    commits: list[Commit] = []
    lines = output.splitlines()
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
        date = datetime.fromisoformat(lines[i + 4])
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
                    path=_normalize_path(path),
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
