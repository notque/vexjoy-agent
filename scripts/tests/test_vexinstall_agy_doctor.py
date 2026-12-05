"""Unit tests for AGY root checks in scripts/vexinstall/doctor.py."""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

from scripts.vexinstall.doctor import Finding, _check_agy_roots


def test_check_agy_roots_flags_broken_symlink(tmp_path: Path) -> None:
    home = tmp_path / "home"
    repo = tmp_path / "repo"
    agy_skills = home / ".gemini" / "config" / "skills"
    agy_skills.mkdir(parents=True)
    os.symlink(tmp_path / "nonexistent", agy_skills / "broken-skill")

    agent_skills = repo / ".agents" / "skills"
    agent_skills.mkdir(parents=True)
    (agent_skills / "ok-skill").mkdir()

    ctx = SimpleNamespace(home=home, repo=repo)
    findings: list[Finding] = []
    _check_agy_roots(ctx, findings)

    assert len(findings) == 1
    assert findings[0].check == "broken-symlink"
    assert findings[0].target == "agy"
    assert "broken-skill" in findings[0].path
