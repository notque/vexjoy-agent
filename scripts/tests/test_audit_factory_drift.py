"""Tests for scripts/audit-factory-drift.py against small synthetic repos.

Each test builds a throwaway git repo with one planted drift and checks that
the audit reports it, and that clean or placeholder cases stay quiet.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS_DIR = Path(__file__).resolve().parent.parent
SCRIPT = SCRIPTS_DIR / "audit-factory-drift.py"
sys.path.insert(0, str(SCRIPTS_DIR))

from lib.script_loader import load_script_module

audit = load_script_module(SCRIPT, "audit_factory_drift_under_test")


def _git_repo(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", str(root)], check=True, timeout=30)
    return root


def _write(root: Path, rel: str, text: str) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


@pytest.fixture()
def repo(tmp_path: Path) -> Path:
    root = _git_repo(tmp_path / "repo")
    _write(root, "skills/meta/demo/SKILL.md", "---\nname: demo\n---\nSee `references/guide.md`.\n")
    _write(root, "skills/meta/demo/references/guide.md", "# Guide\n")
    _write(root, "skills/meta/demo/references/evolve/history.md", "# History\n")
    _write(root, "scripts/real.py", "import argparse\np = argparse.ArgumentParser()\np.add_argument('--json')\n")
    return root


def test_path_refs_reports_broken_ref_and_resolves_skill_relative(repo: Path) -> None:
    _write(
        repo,
        "skills/meta/demo/references/notes.md",
        "Run `scripts/gone.py`, read `references/guide.md`, and `scripts/real.py`.\n",
    )
    result = audit.check_path_refs(repo, allowlist=repo / "none.txt")
    targets = [(f["target"], f["reason"]) for f in result["findings"]]
    assert targets == [("scripts/gone.py", "missing")]
    assert result["findings"][0]["line"] == 1


def test_path_refs_points_a_folded_ref_at_its_real_location(repo: Path) -> None:
    # evolve.md refers to `references/history.md`; the file now lives in references/evolve/.
    _write(repo, "skills/meta/demo/references/evolve.md", "Log it in `references/history.md`.\n")
    result = audit.check_path_refs(repo, allowlist=repo / "none.txt")
    assert result["findings"] == [
        {
            "file": "skills/meta/demo/references/evolve.md",
            "line": 1,
            "target": "references/history.md",
            "reason": "folded",
            "suggestion": "skills/meta/demo/references/evolve/history.md",
        }
    ]


def test_path_refs_skips_placeholders_fences_and_gitignored(repo: Path) -> None:
    _write(repo, ".gitignore", "agents/INDEX.local.json\n")
    _write(
        repo,
        "skills/meta/demo/references/notes.md",
        "Template: `hooks/my-hook.py`, `scripts/X.py`, `skills/<name>/SKILL.md`.\n"
        "Local index: `agents/INDEX.local.json`.\n"
        "```\nnot a ref: `scripts/in-fence.py`\n```\n",
    )
    result = audit.check_path_refs(repo, allowlist=repo / "none.txt")
    assert result["findings"] == []
    assert result["skipped"]["placeholder"] == 2  # `skills/<name>/...` is never captured as a path
    assert result["skipped"]["gitignored"] == 1


def test_path_refs_allowlist_covers_a_finding_and_reports_stale_entries(repo: Path) -> None:
    _write(repo, "skills/meta/demo/references/notes.md", "History: `scripts/retired.py`.\n")
    allow = _write(
        repo,
        "allow.txt",
        "skills/meta/demo/references/notes.md :: scripts/retired.py :: history\n"
        "skills/meta/demo/SKILL.md :: scripts/never.py :: no longer needed\n",
    )
    result = audit.check_path_refs(repo, allowlist=allow)
    assert result["skipped"]["allowlisted"] == 1
    assert [f["reason"] for f in result["findings"]] == ["stale entry for skills/meta/demo/SKILL.md"]


def test_single_letter_skill_dirs_are_real_paths_not_placeholders() -> None:
    assert not audit._is_placeholder("skills/meta/d/references/nope.md")
    assert audit._is_placeholder("scripts/x.py")
    assert audit._is_placeholder("references/X.md")


def test_cli_flags_reports_a_flag_the_script_does_not_accept(repo: Path) -> None:
    _write(repo, "docs/usage.md", "```bash\npython3 scripts/real.py --json\npython3 scripts/real.py --bogus\n```\n")
    result = audit.check_cli_flags(repo)
    assert result["checked"] == 2
    assert [(f["source"], f["line"]) for f in result["findings"]] == [("docs/usage.md", 3)]
    assert "--bogus" in result["findings"][0]["problem"]


def test_doc_counts_reports_a_count_claim_that_drifted(repo: Path) -> None:
    for name in ("agents", "hooks"):
        (repo / name).mkdir(exist_ok=True)
    _write(repo, ".claude/settings.json", json.dumps({"hooks": {}}))
    _write(repo, "README.md", "The toolkit ships 5 scripts.\n")
    result = audit.check_doc_counts(repo)
    assert "error" not in result, result
    claims = [(d["claim"], d["actual"]) for d in result["findings"] if "claim" in d]
    assert claims == [("5 scripts", 1)]


def test_a_crashing_check_reports_error_and_others_still_run(monkeypatch: pytest.MonkeyPatch, repo: Path) -> None:
    def boom(_root: Path) -> dict:
        raise RuntimeError("validator broke")

    monkeypatch.setitem(audit.RUNNERS, "doc-links", boom)
    report = audit.run_checks(["doc-links", "path-refs"], root=repo)
    assert report["checks"]["doc-links"]["status"] == "error"
    assert "validator broke" in report["checks"]["doc-links"]["error"]
    assert report["checks"]["path-refs"]["status"] == "ok"
    assert report["errored"] == ["doc-links"]


def test_advisory_exit_zero_and_strict_exit_one(monkeypatch: pytest.MonkeyPatch, capsys) -> None:
    monkeypatch.setitem(audit.RUNNERS, "path-refs", lambda _root: {"checked": 1, "findings": [{"x": 1}]})
    assert audit.main(["--check", "path-refs"]) == 0
    assert audit.main(["--check", "path-refs", "--strict"]) == 1
    err = capsys.readouterr().err
    assert "check=path-refs status=findings findings=1" in err


def test_live_repo_path_refs_runs_fast_and_emits_json() -> None:
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), "--check", "path-refs", "--json"],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    report = json.loads(proc.stdout)
    assert report["checks"]["path-refs"]["checked"] > 1000
    # The toolkit skill's own references carry no path drift.
    assert not [f for f in report["checks"]["path-refs"]["findings"] if f["file"].startswith("skills/meta/toolkit/")]
