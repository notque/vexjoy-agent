#!/usr/bin/env python3
"""Tests for scripts/right-size-review.py — work-proportional review sizing.

Covers the deterministic tier helper: tier classification by file count and
package count, the max-rule (the larger of file-derived and package-derived
tier wins), boundary cases (5/6, 20/21, 50/51), and the JSON contract.
"""

import json
import subprocess
import sys
import types
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "right-size-review.py"

# Import the module directly for unit-level tests of the pure helper.
sys.path.insert(0, str(SCRIPT.parent))
import importlib.util

_spec = importlib.util.spec_from_file_location("right_size_review", SCRIPT)
rsr = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(rsr)


# --- Pure helper: tier classification ---------------------------------------


@pytest.mark.parametrize(
    "files,pkgs,expected_tier",
    [
        # Tier 1: 1-5 files, 1 pkg
        (1, 1, 1),
        (5, 1, 1),
        # Tier 2: 6-20 files, 1-2 pkg
        (6, 1, 2),
        (6, 2, 2),
        (20, 2, 2),
        # Tier 3: 21-50 files, 3-5 pkg
        (21, 3, 3),
        (50, 5, 3),
        # Tier 4: 50+ files, 5+ pkg
        (51, 6, 4),
        (200, 12, 4),
    ],
)
def test_tier_classification(files, pkgs, expected_tier):
    assert rsr.compute_tier(files, pkgs) == expected_tier


# --- Zero / negative counts (reachable: _git_scope returns (0,0) on an empty
#     diff or a git error, and feeds straight into compute_tier) ---------------


@pytest.mark.parametrize(
    "files,pkgs,expected_tier",
    [
        (0, 0, 1),  # empty diff / git failure -> safe floor Tier 1
        (0, 5, 3),  # no files but many packages -> package signal wins
        (5, 0, 1),  # files present, zero packages -> file signal
    ],
)
def test_zero_count_edge_cases(files, pkgs, expected_tier):
    assert rsr.compute_tier(files, pkgs) == expected_tier


def test_negative_counts_clamped_to_zero():
    # The max(...,0) clamps mean negative inputs degrade to Tier 1, never crash.
    assert rsr.compute_tier(-1, -1) == 1
    assert rsr.compute_tier(-99, 6) == 4  # package signal still applies


# --- _git_scope: the git-derived entry point (the primary real-world path,
#     reached whenever --files is omitted) -----------------------------------


def test_git_scope_with_base_uses_range_syntax(monkeypatch):
    captured = {}

    def _run(cmd, capture_output, text, check):
        captured["cmd"] = cmd
        return types.SimpleNamespace(stdout="a/x.py\na/y.py\nb/z.py\n")

    monkeypatch.setattr(rsr.subprocess, "run", _run)
    files, pkgs = rsr._git_scope("main", "HEAD")
    assert captured["cmd"] == ["git", "diff", "--name-only", "main...HEAD"]
    assert files == 3
    assert pkgs == 2  # {"a", "b"}


def test_git_scope_without_base_uses_working_tree(monkeypatch):
    captured = {}

    def _run(cmd, capture_output, text, check):
        captured["cmd"] = cmd
        return types.SimpleNamespace(stdout="x.py\n")

    monkeypatch.setattr(rsr.subprocess, "run", _run)
    files, pkgs = rsr._git_scope(None, "HEAD")
    assert captured["cmd"] == ["git", "diff", "--name-only", "HEAD"]
    assert files == 1
    assert pkgs == 1  # root file -> {"."}


def test_git_scope_root_files_count_as_one_package(monkeypatch):
    monkeypatch.setattr(
        rsr.subprocess,
        "run",
        lambda *_a, **_k: types.SimpleNamespace(stdout="README.md\nsetup.py\n"),
    )
    files, pkgs = rsr._git_scope("main", "HEAD")
    assert files == 2
    assert pkgs == 1  # both at root -> {"."}


def test_git_scope_ignores_blank_lines(monkeypatch):
    monkeypatch.setattr(
        rsr.subprocess,
        "run",
        lambda *_a, **_k: types.SimpleNamespace(stdout="a/x.py\n\n  \nb/y.py\n"),
    )
    files, pkgs = rsr._git_scope("main", "HEAD")
    assert files == 2
    assert pkgs == 2


def test_git_scope_called_process_error_falls_back_to_zero(monkeypatch):
    def _raise(*a, **k):
        raise subprocess.CalledProcessError(1, "git")

    monkeypatch.setattr(rsr.subprocess, "run", _raise)
    assert rsr._git_scope("main", "HEAD") == (0, 0)


def test_git_scope_missing_git_binary_falls_back_to_zero(monkeypatch):
    def _raise(*a, **k):
        raise FileNotFoundError("git not found")

    monkeypatch.setattr(rsr.subprocess, "run", _raise)
    assert rsr._git_scope("bad-ref", "HEAD") == (0, 0)


def test_cli_git_base_path_runs_without_files_flag():
    # Exercise the default (non --files) branch end-to-end against the real repo.
    proc = _run("--base", "main", "--head", "HEAD")
    assert proc.returncode == 0
    data = json.loads(proc.stdout)
    assert data["tier"] in (1, 2, 3, 4)
    assert "file_count" in data and "package_count" in data


# --- The max-rule: file-tier vs package-tier, larger wins -------------------


def test_max_rule_packages_escalate_above_files():
    # Few files but many packages: package signal escalates the tier.
    # 3 files -> file-tier 1; 6 packages -> package-tier 4. Max wins = 4.
    assert rsr.compute_tier(3, 6) == 4


def test_max_rule_files_escalate_above_packages():
    # Many files but one package: file signal escalates the tier.
    # 60 files -> file-tier 4; 1 package -> package-tier 1. Max wins = 4.
    assert rsr.compute_tier(60, 1) == 4


def test_max_rule_mid_split():
    # 30 files -> file-tier 3; 2 packages -> package-tier 2. Max = 3.
    assert rsr.compute_tier(30, 2) == 3


# --- Composition mapping ----------------------------------------------------


def test_composition_tier1():
    comp = rsr.composition_for_tier(1)
    assert comp["waves"] == []
    assert comp["agent_estimate"] == 3
    assert "parallel-code-review" in comp["recommended"]


def test_composition_tier2():
    comp = rsr.composition_for_tier(2)
    assert comp["waves"] == [1]
    assert comp["agent_estimate"] == 12


def test_composition_tier3():
    comp = rsr.composition_for_tier(3)
    assert comp["waves"] == [1, 2]
    # Wave 1 (12) + Wave 2 subset (5) = 17; Wave 3 conditional on CRITICAL.
    assert comp["agent_estimate"] == 17


def test_composition_tier4():
    comp = rsr.composition_for_tier(4)
    assert comp["waves"] == [1, 2, 3]
    # 12 + 10 + 5 = 27 (Wave 3 upper bound of 4-5).
    assert comp["agent_estimate"] == 27


@pytest.mark.parametrize("tier,native", [(1, 4), (2, 4), (3, 7), (4, 13)])
def test_composition_native_estimate(tier, native):
    # The native script's roster sizes; test_validate_workflow_conformance.py
    # checks the script dispatches exactly these.
    assert rsr.composition_for_tier(tier)["native_agent_estimate"] == native


# --- CLI contract -----------------------------------------------------------


def _run(*args):
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        capture_output=True,
        text=True,
    )
    return proc


def test_cli_emits_json_and_exit_zero():
    proc = _run("--files", "3", "--packages", "1")
    assert proc.returncode == 0
    data = json.loads(proc.stdout)
    assert data["tier"] == 1
    assert data["waves"] == []
    assert data["agent_estimate"] == 3


def test_cli_includes_recommended_and_field_scope_tier():
    proc = _run("--files", "10", "--packages", "1")
    data = json.loads(proc.stdout)
    assert data["tier"] == 2
    assert "recommended" in data
    assert data["FILE_SCOPE_TIER"] == 2


def test_cli_real_scope_carries_a_tier_signal_and_both_estimates():
    data = json.loads(_run("--files", "60", "--packages", "6").stdout)
    assert data["tier"] == 4 and data["tier_signal"] is True
    assert data["agent_estimate"] == 27 and data["native_agent_estimate"] == 13


def test_cli_no_changed_files_is_not_a_tier_signal():
    # An empty diff or a git error must not shrink a comprehensive review.
    data = json.loads(_run("--files", "0").stdout)
    assert data["tier_signal"] is False
    assert "pass no tier" in data["recommended"]


def test_cli_git_error_is_not_a_tier_signal():
    data = json.loads(_run("--base", "no-such-ref-for-right-size-test").stdout)
    assert data["file_count"] == 0 and data["tier_signal"] is False


# --- Findings banner emission (ADR: review-tier-roi) ------------------------


def _banner_line(stdout):
    """Return the rightsizing banner line from mixed stdout, or None."""
    for line in stdout.splitlines():
        if line.startswith("rightsizing:"):
            return line
    return None


def test_findings_flag_emits_banner_line():
    # --findings makes the script print the capture banner the recorder parses.
    proc = _run("--files", "15", "--packages", "4", "--findings", "2C/3H/5M")
    assert proc.returncode == 0
    banner = _banner_line(proc.stdout)
    assert banner is not None
    assert "tier=3" in banner
    assert "files=15" in banner
    assert "packages=4" in banner
    assert "agents_dispatched=17" in banner
    assert "findings=2C/3H/5M" in banner


def test_findings_flag_keeps_json_parseable():
    # The JSON contract still holds: a JSON line is present alongside the banner.
    proc = _run("--files", "15", "--packages", "4", "--findings", "2C/3H/5M")
    json_line = next(line for line in proc.stdout.splitlines() if line.startswith("{"))
    data = json.loads(json_line)
    assert data["tier"] == 3
    assert data["agent_estimate"] == 17


def test_no_banner_without_findings_flag():
    # Default (no --findings): JSON only, no banner — preserves existing callers.
    proc = _run("--files", "15", "--packages", "4")
    assert _banner_line(proc.stdout) is None
    assert json.loads(proc.stdout)["tier"] == 3


# --- Docs agree with the script ------------------------------------------------

_REPO = SCRIPT.parents[1]
_REVIEW_MD = _REPO / "skills" / "process" / "workflow" / "references" / "comprehensive-review.md"
_REVIEW_DOCS = [_REVIEW_MD, *sorted((_REVIEW_MD.parent / "comprehensive-review" / "references").glob("*.md"))]
_DISPATCH_MD = _REPO / "skills" / "meta" / "do" / "references" / "workflow-dispatch.md"
_TOOLKIT_MD = _REVIEW_MD.parent / "toolkit-improvement.md"


@pytest.mark.parametrize("doc", _REVIEW_DOCS, ids=lambda p: p.name)
def test_review_docs_name_only_real_reviewer_agents(doc):
    import re

    named = set(re.findall(r"`(reviewer-[a-z0-9-]+)`", doc.read_text()))
    missing = sorted(n for n in named if not (_REPO / "agents" / f"{n}.md").is_file())
    assert not missing, f"{doc.name} names agents that do not exist: {missing}"


def test_review_doc_states_both_roster_paths_per_tier():
    text = _REVIEW_MD.read_text()
    rows = {
        int(line.split("|")[1].split(",")[0]): line
        for line in text.splitlines()
        if line[:3] in ("| 1", "| 2", "| 3", "| 4")
    }
    for tier in (1, 2, 3, 4):
        comp = rsr.composition_for_tier(tier)
        cells = [c.strip() for c in rows[tier].split("|")]
        assert str(comp["agent_estimate"]) in cells[4], rows[tier]
        assert str(comp["native_agent_estimate"]) in cells[5], rows[tier]
    assert "no tier" in rows[4]


def test_no_tier_means_full_review_in_the_roster_rule():
    text = _DISPATCH_MD.read_text()
    assert "tierOrSmallest" not in text and "tierOrFull" in text
    assert "because the name promises full coverage" in text


def test_toolkit_improvement_doc_cites_a_live_philosophy_heading():
    import re

    headings = set(re.findall(r"^## (.+)$", (_REPO / "docs" / "PHILOSOPHY.md").read_text(), re.M))
    cited = re.findall(r'`docs/PHILOSOPHY\.md`, "([^"]+)"', _TOOLKIT_MD.read_text())
    assert cited and all(c in headings for c in cited), cited
    assert "Tokens Are Expensive" not in _TOOLKIT_MD.read_text()


# --- Blast-radius integration -------------------------------------------------

_GIT_ENV = {
    "GIT_CONFIG_COUNT": "2",
    "GIT_CONFIG_KEY_0": "maintenance.auto",
    "GIT_CONFIG_VALUE_0": "false",
    "GIT_CONFIG_KEY_1": "gc.auto",
    "GIT_CONFIG_VALUE_1": "0",
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@example.invalid",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@example.invalid",
}


def _repo_with_change(tmp_path, files: dict[str, str]):
    import os

    env = {**os.environ, **_GIT_ENV}
    repo = tmp_path / "repo"
    repo.mkdir()

    def git(*args):
        subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, env=env)

    git("init", "-q", "-b", "main")
    (repo / "README.md").write_text("x\n")
    git("add", "-A")
    git("commit", "-q", "-m", "base")
    git("checkout", "-q", "-b", "feat")
    for rel, text in files.items():
        path = repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    git("add", "-A")
    git("commit", "-q", "-m", "change")
    return repo, env


def _run_in(repo, env, *args):
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), *args], cwd=repo, capture_output=True, text=True, env=env, check=False
    )
    assert proc.returncode == 0
    return json.loads(proc.stdout), proc.stderr


def test_high_blast_change_floors_tier_and_adds_recovery_prompts(tmp_path):
    repo, env = _repo_with_change(tmp_path, {"hooks/gate.py": "x = 1\n"})
    data, err = _run_in(repo, env, "--base", "main")
    assert (data["scope_tier"], data["tier"], data["FILE_SCOPE_TIER"]) == (1, 2, 2)
    assert data["blast_radius"] == "high"
    assert data["high_blast_files"] == ["hooks/gate.py"]
    assert any(p.startswith("Hook recovery") for p in data["recovery_prompts"])
    assert "blast_high_floor" in data["reason_codes"]
    assert '"event": "blast_adjustment"' in err


def test_small_low_blast_change_caps_tier(tmp_path):
    files = {f"docs/area{i}/page{j}.md": "doc\n" for i in range(6) for j in range(10)}
    repo, env = _repo_with_change(tmp_path, files)
    data, _ = _run_in(repo, env, "--base", "main")
    assert (data["scope_tier"], data["tier"], data["blast_radius"]) == (4, 2, "low")
    assert data["recovery_prompts"] == []
    assert "blast_low_cap" in data["reason_codes"]


def test_large_low_blast_change_keeps_scope_tier(tmp_path):
    """801+ docs lines escalate risk under pr-risk-policy, so the roster keeps its size."""
    files = {f"docs/area{i}/page{j}.md": "doc\n" * 20 for i in range(6) for j in range(10)}
    repo, env = _repo_with_change(tmp_path, files)
    data, _ = _run_in(repo, env, "--base", "main")
    assert (data["scope_tier"], data["tier"], data["blast_radius"]) == (4, 4, "low")
    assert "blast_low_cap_skipped_size" in data["reason_codes"]


def test_standard_blast_change_keeps_scope_tier(tmp_path):
    repo, env = _repo_with_change(tmp_path, {"src/app.py": "x = 1\n"})
    data, err = _run_in(repo, env, "--base", "main")
    assert (data["scope_tier"], data["tier"], data["blast_radius"]) == (1, 1, "standard")
    assert err == ""


def test_files_mode_without_paths_reports_unknown_blast():
    proc = subprocess.run([sys.executable, str(SCRIPT), "--files", "3"], capture_output=True, text=True, check=False)
    data = json.loads(proc.stdout)
    assert (data["blast_radius"], data["tier"]) == ("unknown", 1)
    assert data["reason_codes"] == ["blast_no_paths"]


def test_blast_tier_flag_applies_in_files_mode():
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), "--files", "3", "--blast-tier", "high"],
        capture_output=True,
        text=True,
        check=False,
    )
    data = json.loads(proc.stdout)
    assert (data["scope_tier"], data["tier"], data["blast_radius"]) == (1, 2, "high")
    assert data["recovery_prompts"] and data["recovery_prompts"][0].startswith("Rollback plan")


def test_apply_blast_floor_and_cap_rules():
    assert rsr.apply_blast(4, "low") == (2, "blast_low_cap")
    assert rsr.apply_blast(4, "low", "small") == (2, "blast_low_cap")
    assert rsr.apply_blast(4, "low", "medium") == (4, "blast_low_cap_skipped_size")
    assert rsr.apply_blast(3, "high") == (3, None)
    assert rsr.apply_blast(1, "unknown") == (1, None)


def test_missing_classifier_falls_back_to_unknown(monkeypatch):
    monkeypatch.setattr(rsr, "_load_risk_classifier", lambda: None)
    result = rsr._blast_for_paths(["hooks/a.py"], None, "HEAD")
    assert result["blast_tier"] == "unknown"
    assert result["reason_codes"] == ["blast_classifier_unavailable"]
