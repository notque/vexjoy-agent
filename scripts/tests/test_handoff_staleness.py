"""Unit tests for scripts/handoff-staleness.py using real temporary Git repos."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "handoff-staleness.py"


def _git(cwd: Path, *args: str) -> str:
    env = os.environ.copy()
    env["GIT_AUTHOR_NAME"] = "Test User"
    env["GIT_AUTHOR_EMAIL"] = "test@example.com"
    env["GIT_COMMITTER_NAME"] = "Test User"
    env["GIT_COMMITTER_EMAIL"] = "test@example.com"
    proc = subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        check=True,
    )
    return proc.stdout.strip()


def _init_repo(tmp_path: Path) -> tuple[Path, str]:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    (repo / "app.py").write_text("print('v1')\n", encoding="utf-8")
    _git(repo, "add", "app.py")
    _git(repo, "commit", "-m", "initial")
    sha = _git(repo, "rev-parse", "HEAD")
    return repo, sha


def _run_cli(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )


def test_fresh_handoff_frontmatter_exits_0(tmp_path: Path) -> None:
    repo, sha = _init_repo(tmp_path)
    now_iso = datetime.now(timezone.utc).isoformat()
    handoff = tmp_path / "handoff.md"
    handoff.write_text(
        f"---\ncommit: {sha}\nbranch: main\ncreated_at: {now_iso}\nfiles:\n  - app.py\n---\n\n# Session Handoff\n",
        encoding="utf-8",
    )

    proc = _run_cli(str(handoff), "--repo", str(repo), "--json")
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout)
    assert data["verdict"] == "FRESH"
    assert data["checks"]["branch_changed"] is False
    assert data["checks"]["commits_since"] == 0
    assert data["checks"]["changed_files"] == []
    assert data["checks"]["deleted_files"] == []
    assert data["checks"]["expired"] is False


def test_branch_commit_and_file_drift_exits_1_drifted(tmp_path: Path) -> None:
    repo, sha = _init_repo(tmp_path)
    now_iso = datetime.now(timezone.utc).isoformat()
    handoff = tmp_path / "handoff.md"
    handoff.write_text(
        f"# Handoff\nCommit: {sha}\nBranch: main\nDate: {now_iso}\nFiles: app.py\n",
        encoding="utf-8",
    )

    _git(repo, "checkout", "-b", "feat/next")
    (repo / "app.py").write_text("print('v2')\n", encoding="utf-8")
    _git(repo, "add", "app.py")
    _git(repo, "commit", "-m", "update app")

    proc = _run_cli(str(handoff), "--repo", str(repo), "--json")
    assert proc.returncode == 1
    data = json.loads(proc.stdout)
    assert data["verdict"] == "DRIFTED"
    assert data["checks"]["branch_changed"] is True
    assert data["checks"]["commits_since"] == 1
    assert data["checks"]["changed_files"] == ["app.py"]


def test_age_only_stale_exits_1_stale(tmp_path: Path) -> None:
    repo, sha = _init_repo(tmp_path)
    old_iso = (datetime.now(timezone.utc) - timedelta(hours=48)).isoformat()
    handoff = tmp_path / "handoff.md"
    handoff.write_text(
        f"---\ncommit: {sha}\nbranch: main\ncreated_at: {old_iso}\nfiles: [app.py]\n---\n",
        encoding="utf-8",
    )

    proc = _run_cli(str(handoff), "--repo", str(repo), "--max-age-hours", "24", "--json")
    assert proc.returncode == 1
    data = json.loads(proc.stdout)
    assert data["verdict"] == "STALE"
    assert data["checks"]["expired"] is True
    assert data["checks"]["commits_since"] == 0
    assert data["checks"]["branch_changed"] is False


def test_missing_sha_exits_1_drifted(tmp_path: Path) -> None:
    repo, _ = _init_repo(tmp_path)
    now_iso = datetime.now(timezone.utc).isoformat()
    handoff = tmp_path / "handoff.md"
    handoff.write_text(
        f"---\ncommit: deadbeefdeadbeefdeadbeefdeadbeefdeadbeef\nbranch: main\ncreated_at: {now_iso}\n---\n",
        encoding="utf-8",
    )

    proc = _run_cli(str(handoff), "--repo", str(repo), "--json")
    assert proc.returncode == 1
    data = json.loads(proc.stdout)
    assert data["verdict"] == "DRIFTED"
    assert data["checks"]["commit_missing"] is True
    assert data["checks"]["commits_since"] is None


def test_missing_handoff_file_exits_2(tmp_path: Path) -> None:
    repo, _ = _init_repo(tmp_path)
    proc = _run_cli(str(tmp_path / "does-not-exist.md"), "--repo", str(repo))
    assert proc.returncode == 2
    assert "error:" in proc.stderr


def test_deleted_recorded_file_triggers_drifted(tmp_path: Path) -> None:
    repo, sha = _init_repo(tmp_path)
    now_iso = datetime.now(timezone.utc).isoformat()
    handoff = tmp_path / "handoff.md"
    handoff.write_text(
        f"---\ncommit: {sha}\nbranch: main\ncreated_at: {now_iso}\nfiles:\n  - app.py\n---\n",
        encoding="utf-8",
    )
    (repo / "app.py").unlink()

    proc = _run_cli(str(handoff), "--repo", str(repo), "--json")
    assert proc.returncode == 1
    data = json.loads(proc.stdout)
    assert data["verdict"] == "DRIFTED"
    assert data["checks"]["deleted_files"] == ["app.py"]


def test_backticked_commit_and_branch_with_trailing_note_parsed_cleanly(tmp_path: Path) -> None:
    repo, sha = _init_repo(tmp_path)
    now_iso = datetime.now(timezone.utc).isoformat()
    handoff = tmp_path / "handoff.md"
    handoff.write_text(
        f"# Handoff\nCommit: `{sha}` (wip)\nBranch: `main` (active)\nDate: {now_iso}\nFiles: app.py\n",
        encoding="utf-8",
    )

    proc = _run_cli(str(handoff), "--repo", str(repo), "--json")
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout)
    assert data["verdict"] == "FRESH"
    assert data["recorded"]["commit"] == sha
    assert data["recorded"]["branch"] == "main"


def test_outside_repo_file_not_duplicated_in_deleted_files(tmp_path: Path) -> None:
    repo, sha = _init_repo(tmp_path)
    now_iso = datetime.now(timezone.utc).isoformat()
    handoff = tmp_path / "handoff.md"
    handoff.write_text(
        f"---\ncommit: {sha}\nbranch: main\ncreated_at: {now_iso}\nfiles:\n  - ../outside.py\n---\n",
        encoding="utf-8",
    )

    proc = _run_cli(str(handoff), "--repo", str(repo), "--json")
    assert proc.returncode == 1
    data = json.loads(proc.stdout)
    assert data["verdict"] == "DRIFTED"
    assert data["checks"]["deleted_files"] == []
    assert any("invalid or outside repo" in r for r in data["reasons"])
    assert not any("deleted:" in r for r in data["reasons"])
