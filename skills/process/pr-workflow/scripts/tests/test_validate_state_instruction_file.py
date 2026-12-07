"""validate_state.find_claude_md prefers AGENTS.md and still reads a legacy CLAUDE.md."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "validate_state.py"


def _load():
    spec = importlib.util.spec_from_file_location("validate_state_under_test", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def vs(tmp_path, monkeypatch):
    mod = _load()
    home = tmp_path / "home"
    (home / ".claude").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(mod, "run_git_command", lambda *_a, **_k: (1, "", ""))
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)
    return mod, work, home


def test_agents_md_wins_over_claude_md(vs):
    mod, work, _ = vs
    (work / "AGENTS.md").write_text("## Git Commit Style\n")
    (work / "CLAUDE.md").write_text("@AGENTS.md\n")
    assert mod.find_claude_md() == Path("AGENTS.md")


def test_legacy_claude_md_still_found(vs):
    mod, work, _ = vs
    (work / "CLAUDE.md").write_text("## Git Commit Style\n")
    assert mod.find_claude_md() == Path("CLAUDE.md")


def test_git_root_agents_md(vs, tmp_path, monkeypatch):
    mod, _, _ = vs
    root = tmp_path / "repo"
    root.mkdir()
    (root / "AGENTS.md").write_text("x\n")
    monkeypatch.setattr(mod, "run_git_command", lambda *_a, **_k: (0, f"{root}\n", ""))
    assert mod.find_claude_md() == root / "AGENTS.md"


def test_global_fallback_prefers_agents_md(vs):
    mod, _, home = vs
    (home / ".claude" / "CLAUDE.md").write_text("x\n")
    assert mod.find_claude_md() == home / ".claude" / "CLAUDE.md"
    (home / ".claude" / "AGENTS.md").write_text("x\n")
    assert mod.find_claude_md() == home / ".claude" / "AGENTS.md"


def test_none_found(vs):
    mod, _, _ = vs
    assert mod.find_claude_md() is None
    assert mod.validate_claude_md()["claude_md_found"] is False
