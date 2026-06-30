"""Build a small, deterministic, isolated git repository for tests."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest


def _git(repo: Path, *args: str, env: dict[str, str]) -> None:
    subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
        env=env,
    )


def _commit(
    repo: Path, env: dict[str, str], name: str, email: str, when: str, files: dict[str, str]
) -> None:
    for rel, content in files.items():
        path = repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        _git(repo, "add", rel, env=env)
    commit_env = {**env, "GIT_AUTHOR_DATE": when, "GIT_COMMITTER_DATE": when}
    _git(
        repo,
        "-c",
        f"user.name={name}",
        "-c",
        f"user.email={email}",
        "commit",
        "-q",
        "-m",
        f"commit by {name}",
        env=commit_env,
    )


@pytest.fixture()
def git_repo(tmp_path: Path) -> Path:
    """A repo with 3 commits (2 by Alice, 1 by Bob) across two months."""
    repo = tmp_path / "repo"
    repo.mkdir()
    # Isolate from the user's real git config.
    env = {
        **os.environ,
        "GIT_CONFIG_GLOBAL": str(tmp_path / "gitconfig"),
        "GIT_CONFIG_SYSTEM": os.devnull,
        "GIT_TERMINAL_PROMPT": "0",
    }
    _git(repo, "-c", "init.defaultBranch=main", "init", "-q", env=env)

    _commit(
        repo, env, "Alice", "alice@example.com", "2026-01-10T10:00:00",
        {"app.py": "print('hi')\n", "README.md": "# Project\n"},
    )
    _commit(
        repo, env, "Bob", "bob@example.com", "2026-01-20T12:00:00",
        {"app.py": "print('hi')\nprint('bye')\n"},
    )
    _commit(
        repo, env, "Alice", "alice@example.com", "2026-02-05T09:00:00",
        {"utils.py": "def f():\n    return 1\n"},
    )
    return repo
