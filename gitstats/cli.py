"""Command-line interface for gitstats."""

from __future__ import annotations

from typing import Optional

import typer
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from gitstats import __version__
from gitstats.analyzer import (
    NotAGitRepository,
    busiest_files,
    collect_commits,
    commits_per_month,
    file_type_breakdown,
    summary,
    top_authors,
)

app = typer.Typer(
    add_completion=False,
    help="Print insightful statistics about a git repository.",
    no_args_is_help=False,
)
console = Console()


def _version_callback(value: bool) -> None:
    if value:
        console.print(f"gitstats {__version__}")
        raise typer.Exit()


def _bar(value: int, peak: int, width: int = 24) -> str:
    if peak <= 0:
        return ""
    filled = max(1, round(value / peak * width)) if value else 0
    return "█" * filled


def _render(commits, top: int) -> None:  # type: ignore[no-untyped-def]
    s = summary(commits)
    console.print(
        Panel.fit(
            f"[bold]{s['commits']}[/] commits · [bold]{s['authors']}[/] authors\n"
            f"[green]+{s['lines_added']}[/] / [red]-{s['lines_deleted']}[/] lines\n"
            f"{s['first_commit']} → {s['last_commit']}",
            title="📊 Repository summary",
        )
    )

    # Commits per month
    months = commits_per_month(commits)
    if months:
        peak = max(months.values())
        month_table = Table(title="Commits per month", show_edge=False)
        month_table.add_column("Month")
        month_table.add_column("Commits", justify="right")
        month_table.add_column("")
        for month, count in months.items():
            month_table.add_row(month, str(count), f"[cyan]{_bar(count, peak)}[/]")
        console.print(month_table)

    # Top authors
    authors = top_authors(commits, top)
    if authors:
        author_table = Table(title=f"Top {len(authors)} authors", show_edge=False)
        author_table.add_column("Author")
        author_table.add_column("Commits", justify="right")
        for name, count in authors:
            author_table.add_row(name, str(count))
        console.print(author_table)

    # File-type breakdown
    types = file_type_breakdown(commits)
    if types:
        type_table = Table(title="Lines changed by file type", show_edge=False)
        type_table.add_column("Type")
        type_table.add_column("Lines", justify="right")
        for ext, lines in types:
            type_table.add_row(ext, str(lines))
        console.print(type_table)

    # Busiest files
    files = busiest_files(commits, top)
    if files:
        file_table = Table(title=f"Top {len(files)} busiest files", show_edge=False)
        file_table.add_column("File")
        file_table.add_column("Commits", justify="right")
        for path, count in files:
            file_table.add_row(path, str(count))
        console.print(file_table)


@app.command()
def stats(
    path: str = typer.Argument(".", help="Path to the git repository."),
    top: int = typer.Option(5, "--top", "-n", min=1, max=50, help="How many rows in top-N tables."),
    _version: Optional[bool] = typer.Option(
        None, "--version", callback=_version_callback, is_eager=True, help="Show version and exit."
    ),
) -> None:
    """Analyze the git repository at PATH and print statistics."""
    try:
        commits = collect_commits(path)
    except NotAGitRepository as exc:
        console.print(f"[red]Error:[/] {exc}")
        raise typer.Exit(code=1)

    if not commits:
        console.print("[yellow]No commits found.[/]")
        raise typer.Exit(code=0)

    _render(commits, top)


if __name__ == "__main__":
    app()
