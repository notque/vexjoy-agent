"""Tests for scripts/check-agy-skill-budget.py."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "check-agy-skill-budget.py"
_SPEC = importlib.util.spec_from_file_location("check_agy_skill_budget", SCRIPT)
casb = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(casb)

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_public_repo_within_antigravity_budget():
    res = casb.check_repo_budget(REPO_ROOT, strict=False)
    assert res["ok"] is True, res["errors"]
    assert res["skills_scanned"] > 0
    assert res["agents_scanned"] == 3
    assert res["estimated_tokens"] <= casb.MAX_AGGREGATE_TOKENS
    for rel in ("skills/meta/do/SKILL.md", "skills/meta/d/SKILL.md"):
        text = (REPO_ROOT / rel).read_text(encoding="utf-8")
        assert "${CLAUDE_SKILL_DIR}" not in text


def test_strict_flags_unexpanded_claude_skill_dir_in_d_skill(tmp_path: Path):
    skill = tmp_path / "skills" / "meta" / "d"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text(
        "---\nname: d\ndescription: Jev router.\n---\n\nSee ${CLAUDE_SKILL_DIR}/references/foo.md\n",
        encoding="utf-8",
    )
    res_loose = casb.check_repo_budget(tmp_path, strict=False)
    assert res_loose["ok"] is True
    res_strict = casb.check_repo_budget(tmp_path, strict=True)
    assert res_strict["ok"] is False
    assert any("skills/meta/d/SKILL.md" in err and "CLAUDE_SKILL_DIR" in err for err in res_strict["errors"])


def test_over_24kb_body_fails(tmp_path: Path):
    skill = tmp_path / "skills" / "meta" / "huge"
    skill.mkdir(parents=True)
    body = "x" * 24500
    (skill / "SKILL.md").write_text(f"---\nname: huge\ndescription: Huge skill.\n---\n\n{body}\n", encoding="utf-8")
    res = casb.check_repo_budget(tmp_path, strict=True)
    assert res["ok"] is False
    assert any("24000 bytes" in err for err in res["errors"])


def test_over_aggregate_token_budget_fails(tmp_path: Path):
    desc = "d" * 1000
    for i in range(90):
        skill = tmp_path / "skills" / "meta" / f"s-{i:02d}"
        skill.mkdir(parents=True)
        (skill / "SKILL.md").write_text(
            f"---\nname: s-{i:02d}\ndescription: {desc}\n---\n\n# s-{i:02d}\n", encoding="utf-8"
        )
    res = casb.check_repo_budget(tmp_path)
    assert res["ok"] is False
    assert any("aggregate customization budget" in err for err in res["errors"])


def test_cli_exits_nonzero_when_over_budget(tmp_path: Path):
    skill = tmp_path / "skills" / "meta" / "huge"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text(
        f"---\nname: huge\ndescription: Huge skill.\n---\n\n{'x' * 24500}\n", encoding="utf-8"
    )
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), "--repo-root", str(tmp_path), "--strict"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 1
