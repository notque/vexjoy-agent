"""Unit tests for scripts/worktree-inventory.py using real temporary Git repos."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "worktree-inventory.py"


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


def _init_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    (repo / "README.md").write_text("base\n", encoding="utf-8")
    _git(repo, "add", "README.md")
    _git(repo, "commit", "-m", "initial commit")
    return repo


def _run_cli(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )


def test_clean_merged_worktree_classified_safe_to_prune_merged(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    wt_dir = tmp_path / "wt-merged"
    _git(repo, "worktree", "add", "-b", "feat/merged", str(wt_dir), "main")

    (wt_dir / "feature.txt").write_text("hello\n", encoding="utf-8")
    _git(wt_dir, "add", "feature.txt")
    _git(wt_dir, "commit", "-m", "add feature")
    _git(repo, "merge", "--ff-only", "feat/merged")

    proc = _run_cli("--repo", str(repo), "--base", "main", "--json")
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout)

    by_path = {Path(w["path"]).resolve(): w for w in data["worktrees"]}
    assert by_path[repo.resolve()]["recommendation"] == "main-checkout"
    merged_rec = by_path[wt_dir.resolve()]
    assert merged_rec["recommendation"] == "safe-to-prune-merged"
    assert merged_rec["merged_into_base"] is True
    assert merged_rec["ahead_base"] == 0
    assert merged_rec["is_dirty"] is False


def test_squash_merged_worktree_classified_safe_to_prune_merged(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    wt_dir = tmp_path / "wt-squash"
    _git(repo, "worktree", "add", "-b", "feat/squash", str(wt_dir), "main")

    (wt_dir / "squashed.txt").write_text("line1\n", encoding="utf-8")
    _git(wt_dir, "add", "squashed.txt")
    _git(wt_dir, "commit", "-m", "part 1")
    (wt_dir / "squashed.txt").write_text("line1\nline2\n", encoding="utf-8")
    _git(wt_dir, "add", "squashed.txt")
    _git(wt_dir, "commit", "-m", "part 2")

    # Squash-merge into main
    _git(repo, "merge", "--squash", "feat/squash")
    _git(repo, "commit", "-m", "squash feat/squash")

    proc = _run_cli("--repo", str(repo), "--base", "main", "--json")
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout)

    by_path = {Path(w["path"]).resolve(): w for w in data["worktrees"]}
    rec = by_path[wt_dir.resolve()]
    assert rec["ahead_base"] == 2
    assert rec["squash_merged"] is True
    assert rec["merged_into_base"] is True
    assert rec["recommendation"] == "safe-to-prune-merged"


def test_dirty_worktree_classified_keep_dirty(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    wt_dir = tmp_path / "wt-dirty"
    _git(repo, "worktree", "add", "-b", "feat/dirty", str(wt_dir), "main")
    (wt_dir / "untracked.txt").write_text("wip\n", encoding="utf-8")

    proc = _run_cli("--repo", str(repo), "--base", "main", "--json")
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout)

    by_path = {Path(w["path"]).resolve(): w for w in data["worktrees"]}
    rec = by_path[wt_dir.resolve()]
    assert rec["is_dirty"] is True
    assert rec["untracked_count"] == 1
    assert rec["recommendation"] == "keep-dirty"


def test_missing_worktree_directory_classified_safe_to_prune_missing(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    wt_dir = tmp_path / "wt-gone"
    _git(repo, "worktree", "add", "-b", "feat/gone", str(wt_dir), "main")
    shutil.rmtree(wt_dir)

    proc = _run_cli("--repo", str(repo), "--base", "main", "--json")
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout)

    gone_records = [w for w in data["worktrees"] if w["branch"] == "feat/gone"]
    assert len(gone_records) == 1
    rec = gone_records[0]
    assert rec["exists"] is False
    assert rec["prunable"] is True
    assert rec["recommendation"] == "safe-to-prune-missing"


def test_json_schema_and_read_only_behavior(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    wt_active = tmp_path / "wt-active"
    _git(repo, "worktree", "add", "-b", "feat/active", str(wt_active), "main")
    (wt_active / "wip.txt").write_text("active\n", encoding="utf-8")
    _git(wt_active, "add", "wip.txt")
    _git(wt_active, "commit", "-m", "active work")

    proc = _run_cli("--repo", str(repo), "--json")
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout)

    assert set(data.keys()) == {"repo", "git_common_dir", "base_ref", "worktrees", "summary"}
    assert data["base_ref"] == "main"
    assert isinstance(data["worktrees"], list)
    assert len(data["worktrees"]) == 2

    required_keys = {
        "path",
        "is_main",
        "exists",
        "bare",
        "detached",
        "branch",
        "head",
        "locked",
        "prunable",
        "dirty_count",
        "untracked_count",
        "is_dirty",
        "upstream",
        "ahead_upstream",
        "behind_upstream",
        "ahead_base",
        "behind_base",
        "merged_into_base",
        "squash_merged",
        "recommendation",
    }
    for wt in data["worktrees"]:
        assert required_keys.issubset(wt.keys())

    # Active unmerged branch stays keep-active and directory still exists
    by_branch = {w["branch"]: w for w in data["worktrees"]}
    assert by_branch["feat/active"]["recommendation"] == "keep-active"
    assert wt_active.is_dir()


def test_invalid_base_ref_exits_2(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    proc = _run_cli("--repo", str(repo), "--base", "--evil-flag")
    assert proc.returncode == 2
    assert "error:" in proc.stderr


def test_locked_worktree_classified_keep_locked(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    wt_dir = tmp_path / "wt-locked"
    _git(repo, "worktree", "add", "-b", "feat/locked", str(wt_dir), "main")
    _git(repo, "worktree", "lock", str(wt_dir))

    proc = _run_cli("--repo", str(repo), "--base", "main", "--json")
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout)

    by_path = {Path(w["path"]).resolve(): w for w in data["worktrees"]}
    rec = by_path[wt_dir.resolve()]
    assert rec["locked"] is True
    assert rec["merged_into_base"] is True
    assert rec["recommendation"] == "keep-locked"
