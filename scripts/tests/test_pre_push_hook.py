"""The pre-push hook that install.sh writes stops a push that CI lint would fail."""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

INSTALL = Path(__file__).resolve().parents[2] / "install.sh"
pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="the hook is a Bash script")


def _git(repo: Path, *args: str) -> str:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env |= {f"GIT_{r}_{f}": "t@localhost" for r in ("AUTHOR", "COMMITTER") for f in ("NAME", "EMAIL")}
    cmd = ["git", "-C", str(repo), *args]
    return subprocess.run(cmd, env=env, capture_output=True, text=True, check=True).stdout.strip()


@pytest.fixture
def push(tmp_path: Path):
    """Push a ref from a repo whose lint exits with the given code. Returns (exit code, stderr)."""
    text = INSTALL.read_text(encoding="utf-8")
    body = re.search(r"_write_git_hook pre-push << 'HOOK'\n(.*?)\nHOOK\n", text, re.DOTALL)
    assert body, "install.sh writes no pre-push hook"
    remote, repo, tools = tmp_path / "remote.git", tmp_path / "repo", tmp_path / "bin"
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
    (repo / "scripts").mkdir()
    _git(repo, "commit", "-q", "--allow-empty", "-m", "first")
    _git(repo, "branch", "old")
    _git(repo, "remote", "add", "origin", str(remote))
    hook = repo / ".git" / "hooks" / "pre-push"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text(body[1] + "\n", encoding="utf-8")
    hook.chmod(0o755)
    tools.mkdir()
    (tools / "ruff").write_text("#!/bin/sh\n", encoding="utf-8")
    (tools / "ruff").chmod(0o755)

    def run(lint_exit: int, *refs: str) -> tuple[int, str]:
        script = f"echo ran >> '{tmp_path}/ran'\necho lint says no\nexit {lint_exit}\n"
        (repo / "scripts" / "ci-local.sh").write_text(script, encoding="utf-8")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "--allow-empty", "-m", "work")
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env["PATH"] = f"{tools}{os.pathsep}{env['PATH']}"
        cmd = ["git", "-C", str(repo), "push", "-q", "origin", *refs]
        proc = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=60, check=False)
        return proc.returncode, proc.stderr

    return run


def test_a_push_that_would_fail_lint_is_blocked(push, tmp_path: Path) -> None:
    code, err = push(1, "main")
    assert code != 0 and "push blocked" in err and "lint says no" in err
    assert _git(tmp_path / "remote.git", "for-each-ref") == ""


def test_a_clean_push_goes_through(push, tmp_path: Path) -> None:
    code, err = push(0, "main")
    assert code == 0, err
    assert (tmp_path / "ran").is_file() and "refs/heads/main" in _git(tmp_path / "remote.git", "for-each-ref")


def test_a_branch_that_is_not_checked_out_and_a_delete_skip_lint(push, tmp_path: Path) -> None:
    assert push(1, "old")[0] == 0
    assert push(1, "--delete", "old")[0] == 0
    assert not (tmp_path / "ran").exists()
