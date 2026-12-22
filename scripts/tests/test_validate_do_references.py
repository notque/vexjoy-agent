"""Tests for scripts/validate-do-references.py — /do control-law name integrity.

The validator asserts every component name in skills/meta/do/SKILL.md's verb
maps, fallback clauses, error handling, and Phase 3 rows resolves in
skills/INDEX.json, agents/INDEX.json, or the pipeline index. These tests prove
both directions: the shipped file passes, and re-introducing a phantom name
(the exact defect class this validator exists to block) fails the build.

Run with: python3 -m pytest scripts/tests/test_validate_do_references.py -v
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "validate-do-references.py"
SKILL_FILE = REPO_ROOT / "skills" / "meta" / "do" / "SKILL.md"
REFS_DIR = SKILL_FILE.parent / "references"
COLD_REFS = ("error-handling.md", "routing-telemetry.md")


def _run(skill_file: Path, repo_root: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--skill-file", str(skill_file), "--repo-root", str(repo_root)],
        capture_output=True,
        text=True,
    )


def _skill_copy(tmp_path: Path, old: str, new: str) -> Path:
    """Copy the real SKILL.md (+ cold refs) with one substring swapped; assert the swap hit."""
    text = SKILL_FILE.read_text(encoding="utf-8")
    assert old in text, f"fixture drift: {old!r} not in SKILL.md — update this test"
    out = tmp_path / "SKILL.md"
    out.write_text(text.replace(old, new), encoding="utf-8")
    refs = tmp_path / "references"
    refs.mkdir(exist_ok=True)
    for name in COLD_REFS:
        shutil.copy(REFS_DIR / name, refs / name)
    return out


def test_phantom_skill_in_the_rules_fails(tmp_path: Path, public_index_repo: Path) -> None:
    """A rule that names a nonexistent skill exits 1 and names it."""
    modified = _skill_copy(tmp_path, "`game-dev`, which picks", "`made-up-skill-zz`, which picks")
    result = _run(modified, public_index_repo)
    assert result.returncode == 1
    assert "made-up-skill-zz" in result.stdout


@pytest.mark.parametrize("anchor", ["installed private agent fits", "| New skill, hook, or pipeline |"])
def test_phantom_after_the_rules_fails(tmp_path: Path, public_index_repo: Path, anchor: str) -> None:
    """The run section and the load table are scanned too."""
    modified = _skill_copy(tmp_path, anchor, f"{anchor} `made-up-skill-zz`")
    result = _run(modified, public_index_repo)
    assert result.returncode == 1
    assert "made-up-skill-zz" in result.stdout


def test_phantom_pipeline_in_overrides_fails(tmp_path: Path, public_index_repo: Path) -> None:
    """A pipeline annotation naming a nonexistent pipeline exits 1."""
    modified = _skill_copy(tmp_path, "`systematic-refactoring`", "`not-a-real-pipeline`")
    result = _run(modified, public_index_repo)
    assert result.returncode == 1
    assert "not-a-real-pipeline" in result.stdout


def test_voice_profile_names_accepted(tmp_path: Path, public_index_repo: Path) -> None:
    """voice-* names pass: profiles are user-level skills outside the repo index."""
    modified = _skill_copy(tmp_path, "`domain-research`", "`domain-research`, `voice-zz-test-profile`")
    result = _run(modified, public_index_repo)
    assert result.returncode == 0, result.stdout + result.stderr


def test_stale_prose_term_fails(tmp_path: Path, public_index_repo: Path) -> None:
    """A PROSE_TERMS entry with zero occurrences in scope exits 1 — a stale
    allowlist entry would let a future phantom silently reuse the name."""
    modified = _skill_copy(tmp_path, "# /do - Graph Loop Router", "# /do - Graph Loop Router")
    ref = tmp_path / "references" / "routing-telemetry.md"
    text = ref.read_text(encoding="utf-8")
    assert "right-sizing" in text, "fixture drift: update this test"
    ref.write_text(text.replace("right-sizing", "sizing"), encoding="utf-8")
    result = _run(modified, public_index_repo)
    assert result.returncode == 1
    assert "STALE ALLOWLIST" in result.stdout
    assert "right-sizing" in result.stdout


def test_missing_region_anchor_fails(tmp_path: Path, public_index_repo: Path) -> None:
    """Restructuring an anchored region away fails loudly, not silently."""
    modified = _skill_copy(tmp_path, "## 2. Run", "## Renamed Section")
    result = _run(modified, public_index_repo)
    assert result.returncode == 1
    assert "anchor not found" in result.stdout


def test_phantom_in_cold_reference_fails(tmp_path: Path, public_index_repo: Path) -> None:
    """A phantom name in a scanned cold reference file exits 1 and names it."""
    modified = _skill_copy(tmp_path, "# /do - Graph Loop Router", "# /do - Graph Loop Router")
    ref = tmp_path / "references" / "error-handling.md"
    text = ref.read_text(encoding="utf-8")
    anchor = "process"
    assert anchor in text, "fixture drift: update this test"
    ref.write_text(text.replace(anchor, "made-up-verifier-zz", 1), encoding="utf-8")
    result = _run(modified, public_index_repo)
    assert result.returncode == 1
    assert "made-up-verifier-zz" in result.stdout


def test_missing_cold_reference_fails(tmp_path: Path, public_index_repo: Path) -> None:
    """Deleting a scanned cold reference fails loudly — coverage cannot drop."""
    modified = _skill_copy(tmp_path, "# /do - Graph Loop Router", "# /do - Graph Loop Router")
    (tmp_path / "references" / "routing-telemetry.md").unlink()
    result = _run(modified, public_index_repo)
    assert result.returncode == 1
    assert "cold reference not found" in result.stdout
