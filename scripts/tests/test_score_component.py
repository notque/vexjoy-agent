"""Tests for scripts/score-component.py deterministic scoring."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
SCRIPT = REPO_ROOT / "scripts" / "score-component.py"

# The routing-registration check reads agents/skills INDEX.json, which are
# generated and gitignored. Point it at a tmp public build.
pytestmark = pytest.mark.usefixtures("use_public_index")


AGENT_FIXTURE = """---
name: acme-overlay-engineer
description: Private overlay agent used as a scoring fixture.
allowed-tools:
  - Read
---

# Acme overlay agent

## Instructions

### Phase 1: Work
Do the work.
"""


@pytest.fixture
def overlay_agent(tmp_path, monkeypatch) -> Path:
    """A private overlay agent file plus an index that registers it.

    The repo ships no agents since plans/009, so agent scoring runs on a fixture.
    """
    agent = tmp_path / "agents" / "acme-overlay-engineer.md"
    agent.parent.mkdir()
    agent.write_text(AGENT_FIXTURE, encoding="utf-8")
    index = tmp_path / "index"
    index.mkdir()
    (index / "agents.json").write_text(json.dumps({"agents": {"acme-overlay-engineer": {}}}), encoding="utf-8")
    monkeypatch.setenv("VEXJOY_INDEX_DIR", str(index))
    return agent


def run_script(*args: str, expect_rc: int | None = 0) -> subprocess.CompletedProcess[str]:
    """Run score-component.py with given arguments."""
    result = subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
    )
    assert expect_rc is None or result.returncode == expect_rc, (
        f"Expected rc={expect_rc}, got {result.returncode}\nstderr: {result.stderr}\nstdout: {result.stdout}"
    )
    return result


class TestSingleComponent:
    """Test scoring individual component files."""

    def test_score_agent(self, overlay_agent: Path) -> None:
        result = run_script(str(overlay_agent), expect_rc=None)
        assert "Component Health Score" in result.stdout
        assert "Type: agent" in result.stdout
        assert "TOTAL:" in result.stdout

    def test_score_skill(self) -> None:
        # skills/meta/docs-sync-checker/SKILL.md grades B. The test validates scoring
        # runs against a real skill, not a specific grade. Couples to the live
        # file by design; rc tracks whatever grade that file currently earns.
        result = run_script("skills/meta/docs-sync-checker/SKILL.md", expect_rc=0)
        assert "Component Health Score" in result.stdout
        assert "Type: skill" in result.stdout


class TestBatchMode:
    """Test --all-agents and --all-skills flags."""

    def test_all_agents_runs(self) -> None:
        # The repo ships few or no agents after plans/009; an empty batch exits 0.
        result = run_script("--all-agents", "--json", expect_rc=None)
        data = json.loads(result.stdout)
        assert data["summary"]["total_components"] >= 0
        assert "results" in data

    def test_all_skills_runs(self) -> None:
        # Exit code 1 is expected when some skills grade below B
        result = run_script("--all-skills", "--json", expect_rc=1)
        data = json.loads(result.stdout)
        assert data["summary"]["total_components"] > 0

    def test_summary_table_shown_for_multiple(self, overlay_agent: Path) -> None:
        result = run_script(str(overlay_agent), "skills/meta/docs-sync-checker/SKILL.md", expect_rc=None)
        assert "Summary" in result.stdout
        assert "Average:" in result.stdout


class TestJsonOutput:
    """Test --json flag produces valid, structured JSON."""

    def test_json_structure(self, overlay_agent: Path) -> None:
        result = run_script(str(overlay_agent), "--json", expect_rc=None)
        data = json.loads(result.stdout)
        assert "results" in data
        assert "summary" in data
        assert len(data["results"]) == 1

        entry = data["results"][0]
        assert entry["type"] == "agent"
        assert "total" in entry
        assert "max_total" in entry
        assert "grade" in entry
        assert "checks" in entry
        assert isinstance(entry["checks"], list)

    def test_json_check_fields(self) -> None:
        result = run_script("skills/meta/docs-sync-checker/SKILL.md", "--json", expect_rc=0)
        data = json.loads(result.stdout)
        check = data["results"][0]["checks"][0]
        assert "name" in check
        assert "status" in check
        assert "earned" in check
        assert "max" in check
        assert check["status"] in ("PASS", "FAIL", "PART")


class TestErrorHandling:
    """Test error cases return correct exit codes."""

    def test_missing_file(self) -> None:
        run_script("nonexistent.md", expect_rc=2)

    def test_no_arguments(self) -> None:
        run_script(expect_rc=2)

    def test_non_component_file(self) -> None:
        run_script("scripts/score-component.py", expect_rc=2)


class TestCheckLogic:
    """Test individual check functions via subprocess with specific inputs."""

    def test_frontmatter_pass(self, overlay_agent: Path) -> None:
        """Valid frontmatter detected via an agent with known good frontmatter."""
        result = run_script(str(overlay_agent), "--json", expect_rc=None)
        data = json.loads(result.stdout)
        checks = {c["name"]: c for c in data["results"][0]["checks"]}
        assert checks["Valid YAML frontmatter"]["status"] == "PASS"
        assert checks["Valid YAML frontmatter"]["earned"] == 10

    def test_workflow_instructions_check(self) -> None:
        """Workflow instructions check detects phases and gates in a phased skill."""
        result = run_script("skills/meta/docs-sync-checker/SKILL.md", "--json", expect_rc=0)
        data = json.loads(result.stdout)
        checks = {c["name"]: c for c in data["results"][0]["checks"]}
        assert checks["Workflow instructions"]["status"] == "PASS"

    def test_secret_detection_clean_agent(self, overlay_agent: Path) -> None:
        """No secrets in a standard agent."""
        result = run_script(str(overlay_agent), "--check-secrets", "--json", expect_rc=None)
        data = json.loads(result.stdout)
        entry = data["results"][0]
        assert entry["secret_penalty"] == 0
        assert entry["secrets_found"] == []

    def test_routing_registration_check(self, overlay_agent: Path) -> None:
        """Registered overlay agent passes routing check."""
        result = run_script(str(overlay_agent), "--json", expect_rc=None)
        data = json.loads(result.stdout)
        checks = {c["name"]: c for c in data["results"][0]["checks"]}
        assert checks["Registered in routing"]["status"] == "PASS"
