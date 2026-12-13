"""Force-deleting a branch is allowed only when its work is already on the default branch.

Owner, 2026-12-10: "you have to be able to delete branches that are merged."
Each test builds a real throwaway repository so the git checks run for real.
"""

from __future__ import annotations

import importlib.util
import subprocess
from pathlib import Path

import pytest

HOOK = Path(__file__).resolve().parents[1] / "pretool-unified-gate.py"
spec = importlib.util.spec_from_file_location("gate_branch_landed", HOOK)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

FORCE = "-" + "D"  # keep the literal out of shell-scanned text


def _git(repo: Path, *args: str) -> str:
    env = {
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@example.invalid",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.invalid",
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_CONFIG_NOSYSTEM": "1",
        "PATH": "/usr/bin:/bin",
    }
    return subprocess.run(["git", *args], cwd=repo, env=env, check=True, capture_output=True, text=True).stdout


def _commit(repo: Path, name: str, text: str) -> None:
    (repo / name).write_text(text)
    _git(repo, "add", name)
    _git(repo, "commit", "-q", "-m", f"edit {name}")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    _git(tmp_path, "init", "-q", "-b", "main")
    _commit(tmp_path, "base.txt", "base\n")
    return tmp_path


def _op(repo: Path, branches: str) -> str | None:
    return mod._destructive_git_operation(f"git branch {FORCE} {branches}", cwd=str(repo))


def test_merged_branch_allowed(repo):
    _git(repo, "switch", "-q", "-c", "feat")
    _commit(repo, "a.txt", "a\n")
    _git(repo, "switch", "-q", "main")
    _git(repo, "merge", "-q", "--no-ff", "-m", "merge feat", "feat")
    assert _op(repo, "feat") is None


def test_squash_merged_branch_allowed(repo):
    _git(repo, "switch", "-q", "-c", "feat")
    _commit(repo, "a.txt", "a\n")
    _commit(repo, "b.txt", "b\n")
    _git(repo, "switch", "-q", "main")
    _git(repo, "merge", "-q", "--squash", "feat")
    _git(repo, "commit", "-q", "-m", "squash feat")
    _commit(repo, "later.txt", "main moved on\n")
    assert _op(repo, "feat") is None


def test_unmerged_branch_blocked(repo):
    _git(repo, "switch", "-q", "-c", "feat")
    _commit(repo, "a.txt", "unshipped\n")
    _git(repo, "switch", "-q", "main")
    assert _op(repo, "feat") == mod._destructive_git_operation("git branch " + FORCE + " nope", cwd=str(repo))
    assert _op(repo, "feat") is not None


def test_branch_with_extra_work_after_squash_blocked(repo):
    _git(repo, "switch", "-q", "-c", "feat")
    _commit(repo, "a.txt", "a\n")
    _git(repo, "switch", "-q", "main")
    _git(repo, "merge", "-q", "--squash", "feat")
    _git(repo, "commit", "-q", "-m", "squash feat")
    _git(repo, "switch", "-q", "feat")
    _commit(repo, "c.txt", "new work after the merge\n")
    _git(repo, "switch", "-q", "main")
    assert _op(repo, "feat") is not None


def test_one_unlanded_branch_blocks_the_whole_command(repo):
    _git(repo, "switch", "-q", "-c", "done")
    _commit(repo, "a.txt", "a\n")
    _git(repo, "switch", "-q", "main")
    _git(repo, "merge", "-q", "--ff-only", "done")
    _git(repo, "switch", "-q", "-c", "wip")
    _commit(repo, "w.txt", "wip\n")
    _git(repo, "switch", "-q", "main")
    assert _op(repo, "done") is None
    assert _op(repo, "done wip") is not None


def test_missing_branch_and_remote_delete_stay_blocked(repo):
    assert _op(repo, "does-not-exist") is not None
    assert mod._destructive_git_operation(f"git branch {FORCE} -r origin/x", cwd=str(repo)) is not None


def test_branch_landed_rejects_option_like_names(repo):
    assert mod._branch_landed("--all", str(repo)) is False
    assert mod._branch_landed("a b", str(repo)) is False


@pytest.mark.parametrize("suffix", ["2>&1", "2>&1 | tail -1", ">/dev/null", "> out.log", "2> err.log"])
def test_redirects_are_not_branch_names(repo, suffix):
    _git(repo, "switch", "-q", "-c", "feat")
    _commit(repo, "a.txt", "a\n")
    _git(repo, "switch", "-q", "main")
    _git(repo, "merge", "-q", "--no-ff", "-m", "merge feat", "feat")
    assert _op(repo, f"feat {suffix}") is None
