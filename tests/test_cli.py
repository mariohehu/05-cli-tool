"""Tests for the Typer CLI."""

from __future__ import annotations

from pathlib import Path

from typer.testing import CliRunner

from gitstats import __version__
from gitstats.cli import app

runner = CliRunner()


def test_version() -> None:
    result = runner.invoke(app, ["--version"])
    assert result.exit_code == 0
    assert __version__ in result.stdout


def test_stats_on_repo(git_repo: Path) -> None:
    result = runner.invoke(app, [str(git_repo)])
    assert result.exit_code == 0
    out = result.stdout
    assert "Repository summary" in out
    assert "Alice" in out
    assert "Commits per month" in out


def test_stats_non_repo(tmp_path: Path) -> None:
    result = runner.invoke(app, [str(tmp_path)])
    assert result.exit_code == 1
    assert "Error" in result.stdout


def test_help() -> None:
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    assert "statistics" in result.stdout.lower()
