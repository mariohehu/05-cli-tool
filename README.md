# gitstats

A command-line tool that prints **insightful statistics about any git repository**: commit activity
per month, top contributors, lines changed by file type, and the files that change most often.

Built with **Python + Typer + Rich** — a small, focused CLI with clean output, proper `--help` /
`--version`, and a fully unit-tested analysis core.

```
$ gitstats .
╭───── 📊 Repository summary ─────╮
│ 120 commits · 1 authors         │
│ +8421 / -1203 lines             │
│ 2026-01-10 → 2026-06-30         │
╰─────────────────────────────────╯
            Commits per month
  Month     Commits
  2026-01        14   ████████
  2026-02        31   ████████████████████
  ...
```

> _Record a terminal GIF (e.g. with `asciinema` or `terminalizer`) and embed it here — it's the most
> persuasive thing in a CLI README._

---

## ✨ Features

- **Commits per month** with inline bar chart.
- **Top contributors** by commit count.
- **Lines changed by file type** (`.py`, `.ts`, `.md`, …).
- **Busiest files** — touched by the most commits.
- **Clean UX:** `--help`, `--version`, `--top/-n` to size the tables, useful errors (not stack traces).
- **Tested:** the parsing + analysis are pure functions covered by pytest, including an integration
  test that builds a real temporary repo.

---

## 🚀 Install & run

```bash
# from this folder
python -m venv .venv
# Windows:  .venv\Scripts\activate   |   macOS/Linux:  source .venv/bin/activate
pip install -e .

gitstats .                 # analyze the current repo
gitstats /path/to/repo -n 10
gitstats --version
```

Or run without installing:

```bash
pip install -r <(echo "typer>=0.12"; echo "rich>=13.7")
python -m gitstats.cli .
```

### Run the tests

```bash
pip install -e ".[dev]"
pytest
```

---

## 🧠 Design

The subprocess boundary is tiny — `run_git_log()` shells out to `git log --numstat` with a custom
pretty-format. Everything else is a **pure function** over parsed `Commit` objects:

```
gitstats/
├── analyzer.py   # run_git_log + parse_git_log + pure stats functions
└── cli.py        # Typer app + Rich rendering
tests/            # pure-parser tests, analysis tests, CLI tests, real-repo integration
```

This makes the analysis trivial to unit-test (feed `parse_git_log` a fixed string) and keeps the CLI
layer thin.
