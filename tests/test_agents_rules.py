"""Rules in AGENTS.md that only a look at the whole repo can check."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def _tracked(ref: str | None = None) -> list[str]:
    cmd = ["ls-tree", "-r", "--name-only", ref] if ref else ["ls-files"]
    out = subprocess.run(["git", "-C", str(REPO), *cmd], capture_output=True, text=True, check=True).stdout
    return out.splitlines()


def claude_md(paths: list[str]) -> list[str]:
    return [p for p in paths if p.rsplit("/", 1)[-1].lower() == "claude.md"]


def test_no_claude_md_is_tracked() -> None:
    """One next to AGENTS.md makes Claude Code skip AGENTS.md."""
    assert claude_md(["a/b.md", "CLAUDE.md", "x/Claude.md"]) == ["CLAUDE.md", "x/Claude.md"]
    assert claude_md(_tracked()) == []


def test_every_check_in_the_rule_table_exists() -> None:
    text = (REPO / "docs/for-developers.md").read_text(encoding="utf-8")
    table = text.split("### Rules and what enforces them\n", 1)[1].split("\n### ", 1)[0]
    named = set(re.findall(r"`((?:scripts|hooks|tests|\.github)/[\w./-]+\.\w+)`", table))
    assert len(named) >= 12
    assert [p for p in sorted(named) if not (REPO / p).is_file()] == []


def test_project_skills_reach_git() -> None:
    proc = subprocess.run(["git", "check-ignore", "-q", "--no-index", ".claude/skills"], cwd=REPO, check=False)
    assert proc.returncode == 1


def test_no_ab_test_cases_or_results_are_tracked() -> None:
    """They hold real requests, so they stay on the machine that runs the tests."""
    private = ("evals/skills/", "scripts/routing-ab-results/", "scripts/routing-ab-corpus")
    assert [p for p in _tracked() if p.startswith(private)] == []
