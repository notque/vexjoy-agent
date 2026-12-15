"""Tests for hooks/posttool-scope-claims-check.py (PostToolUse:Bash scope reconciliation)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

HOOKS_DIR = Path(__file__).resolve().parents[1]
HOOK = HOOKS_DIR / "posttool-scope-claims-check.py"
sys.path.insert(0, str(HOOKS_DIR / "lib"))

import scope_claims_lib as lib

INLINE_REFACTOR = (
    "from pathlib import Path\n"
    "for p in ('src/a.py', 'docs/b.md'):\n"
    "    path = Path(p)\n"
    "    path.write_text(path.read_text() + 'edited\\n')\n"
)


def _env(tmp_path: Path) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(
        {
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_AUTHOR_NAME": "t",
            "GIT_AUTHOR_EMAIL": "t@example.invalid",
            "GIT_COMMITTER_NAME": "t",
            "GIT_COMMITTER_EMAIL": "t@example.invalid",
            "HOME": str(tmp_path / "home"),
            "CLAUDE_LEARNING_DIR": str(tmp_path / "learning"),
        }
    )
    env.pop("POSTTOOL_SCOPE_CLAIMS_CHECK_BYPASS", None)
    return env


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    (root / "src").mkdir(parents=True)
    (root / "docs").mkdir()
    (root / "src" / "a.py").write_text("a\n")
    (root / "docs" / "b.md").write_text("b\n")
    (tmp_path / "home").mkdir()
    env = _env(tmp_path)
    for args in (["init", "-q", "-b", "main"], ["add", "."], ["commit", "-qm", "init"]):
        subprocess.run(["git", *args], cwd=root, env=env, check=True, capture_output=True)
    return root


def _run_hook(cwd: Path, tmp_path: Path, command: str = "python3 refactor.py", **extra_env: str) -> dict | None:
    payload = {
        "session_id": "scope-test",
        "hook_event_name": "PostToolUse",
        "tool_name": "Bash",
        "cwd": str(cwd),
        "tool_input": {"command": command},
        "tool_response": {"stdout": "", "exit_code": 0},
    }
    env = {**_env(tmp_path), **extra_env}
    result = subprocess.run(
        [sys.executable, str(HOOK)],
        input=json.dumps(payload),
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "Traceback" not in result.stderr
    return json.loads(result.stdout) if result.stdout.strip() else None


def _inline_python(repo: Path) -> None:
    subprocess.run([sys.executable, "-c", INLINE_REFACTOR], cwd=repo, check=True)


def _events(repo: Path) -> list[dict]:
    path = lib.ledger_dir(repo / ".git") / lib.EVENTS_NAME
    return [json.loads(line) for line in path.read_text().splitlines()]


def test_inline_python_mutation_outside_the_claim_is_reported(repo: Path, tmp_path: Path) -> None:
    lib.make_claim(repo / ".git", repo, "w1", ["src/"])
    _inline_python(repo)
    output = _run_hook(repo, tmp_path)
    context = output["hookSpecificOutput"]["additionalContext"]
    assert context.startswith("[scope-claims] ")
    assert "out-of-scope: docs/b.md" in context
    assert "src/a.py" not in context.split("Claimed scope:")[0]
    assert "decision" not in output
    reconcile = [e for e in _events(repo) if e["event"] == "reconcile"]
    assert reconcile[-1]["reason"] == "violation" and reconcile[-1]["out_of_scope_count"] == 1


def test_same_change_is_reported_once_then_again_after_a_new_edit(repo: Path, tmp_path: Path) -> None:
    lib.make_claim(repo / ".git", repo, "w1", ["src/"])
    _inline_python(repo)
    assert _run_hook(repo, tmp_path) is not None
    assert _run_hook(repo, tmp_path, command="ls") is None
    assert [e for e in _events(repo) if e["event"] == "reconcile"][-1]["reason"] == "already-reported"
    target = repo / "docs" / "b.md"
    target.write_text("edited again\n")
    os.utime(target, ns=(target.stat().st_atime_ns, target.stat().st_mtime_ns + 1_000_000))
    assert "docs/b.md" in _run_hook(repo, tmp_path)["hookSpecificOutput"]["additionalContext"]


def test_dirty_files_from_before_the_claim_are_baseline(repo: Path, tmp_path: Path) -> None:
    (repo / "docs" / "b.md").write_text("dirty before claim\n")
    baseline = lib.file_mtimes(repo, lib.git_changed_files(repo))
    lib.make_claim(repo / ".git", repo, "w1", ["src/"], baseline=baseline)
    (repo / "src" / "a.py").write_text("in scope\n")
    assert _run_hook(repo, tmp_path) is None


def test_enforce_claim_adds_a_block_decision_without_reverting(repo: Path, tmp_path: Path) -> None:
    lib.make_claim(repo / ".git", repo, "w1", ["src/"], enforce=True)
    _inline_python(repo)
    output = _run_hook(repo, tmp_path)
    assert output["decision"] == "block"
    assert "--enforce" in output["reason"]
    assert (repo / "docs" / "b.md").read_text() == "b\nedited\n"
    repeat = _run_hook(repo, tmp_path, command="ls")
    assert repeat["decision"] == "block", "an enforced claim keeps blocking until the violation is resolved"


def test_path_claimed_by_another_worktree_is_reported(repo: Path, tmp_path: Path) -> None:
    other = tmp_path / "wt2"
    subprocess.run(
        ["git", "worktree", "add", "-q", str(other), "-b", "two"],
        cwd=repo,
        env=_env(tmp_path),
        check=True,
        capture_output=True,
    )
    lib.make_claim(repo / ".git", other, "w2", ["docs/"])
    lib.make_claim(repo / ".git", repo, "w1", ["src/", "docs/b.md"], allow_overlap=True)
    _inline_python(repo)
    context = _run_hook(repo, tmp_path)["hookSpecificOutput"]["additionalContext"]
    assert "claimed-by-other: docs/b.md (holder w2)" in context
    assert "out-of-scope" not in context


def test_no_claim_for_this_worktree_means_no_check(repo: Path, tmp_path: Path) -> None:
    other = tmp_path / "wt2"
    subprocess.run(
        ["git", "worktree", "add", "-q", str(other), "-b", "two"],
        cwd=repo,
        env=_env(tmp_path),
        check=True,
        capture_output=True,
    )
    lib.make_claim(repo / ".git", other, "w2", ["src/"])
    _inline_python(repo)
    assert _run_hook(repo, tmp_path) is None
    assert not any(e["event"] == "reconcile" for e in _events(repo))


def test_expired_claim_turns_the_check_off(repo: Path, tmp_path: Path) -> None:
    lib.make_claim(repo / ".git", repo, "w1", ["src/"], ttl_s=60, now=1000.0)
    _inline_python(repo)
    assert _run_hook(repo, tmp_path) is None


def test_non_bash_tools_bypass_env_and_non_repos_are_silent(repo: Path, tmp_path: Path) -> None:
    lib.make_claim(repo / ".git", repo, "w1", ["src/"])
    _inline_python(repo)
    assert _run_hook(repo, tmp_path, POSTTOOL_SCOPE_CLAIMS_CHECK_BYPASS="1") is None
    outside = tmp_path / "plain"
    outside.mkdir()
    assert _run_hook(outside, tmp_path) is None
    payload = {"tool_name": "Read", "cwd": str(repo), "tool_input": {"file_path": "x"}}
    result = subprocess.run(
        [sys.executable, str(HOOK)], input=json.dumps(payload), env=_env(tmp_path), capture_output=True, text=True
    )
    assert result.returncode == 0 and result.stdout == ""


def test_malformed_stdin_fails_open(tmp_path: Path) -> None:
    result = subprocess.run(
        [sys.executable, str(HOOK)], input="{not json", env=_env(tmp_path), capture_output=True, text=True
    )
    assert result.returncode == 0 and result.stdout == ""
