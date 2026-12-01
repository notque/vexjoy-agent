"""Extra security-review-hook tests: path handling, scanner-less fallback, commit gate switches.

Fixture code is assembled from fragments so this file holds no scanner pattern.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

HOOKS_DIR = Path(__file__).resolve().parents[1]
HOOK = HOOKS_DIR / "security-review-hook.py"

HIGH_LINE = "os." + "system(cmd)\n"


def _git(repo: Path, *args: str) -> None:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update({"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"})
    subprocess.run(["git", *args], cwd=repo, env=env, capture_output=True, text=True, check=True)


def _committed_repo(root: Path, name: str, body: str, *, repo_name: str = "repo") -> Path:
    repo = root / repo_name
    repo.mkdir()
    _git(repo, "init", "--quiet", "-b", "main")
    (repo / name).write_text(body, encoding="utf-8")
    _git(repo, "add", name)
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "--quiet", "-m", "base")
    return repo


def _hook(
    event: dict,
    *,
    home: Path,
    hook: Path = HOOK,
    proc_cwd: str = "/",
    env_extra: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith("VEXJOY_SECURITY_REVIEW") and k not in ("CLAUDE_PROJECT_DIR", "CLAUDE_HOOKS_DEBUG")
    }
    env["HOME"] = str(home)
    env.update(env_extra or {})
    return subprocess.run(
        [sys.executable, str(hook)],
        input=json.dumps(event),
        capture_output=True,
        text=True,
        cwd=proc_cwd,
        env=env,
        timeout=60,
        check=False,
    )


def _context(proc: subprocess.CompletedProcess[str]) -> str:
    assert proc.returncode == 0, proc.stderr
    if not proc.stdout.strip():
        return ""
    return json.loads(proc.stdout).get("hookSpecificOutput", {}).get("additionalContext", "") or ""


def _post(file_path: str | None, cwd: Path | None = None) -> dict:
    tool_input = {} if file_path is None else {"file_path": file_path}
    event: dict = {"hook_event_name": "PostToolUse", "tool_name": "Edit", "tool_input": tool_input}
    if cwd is not None:
        event["cwd"] = str(cwd)
    return event


@pytest.fixture
def scannerless_hook(tmp_path: Path) -> Path:
    """A copy of the hook with no scripts/security-review-scan.py reachable."""
    deploy = tmp_path / "deploy" / "hooks"
    deploy.mkdir(parents=True)
    shutil.copy(HOOK, deploy / HOOK.name)
    (deploy / "lib").symlink_to(HOOKS_DIR / "lib")
    return deploy / HOOK.name


# --- PostToolUse path resolution -------------------------------------------------


def test_relative_edit_path_resolves_against_event_cwd(tmp_path):
    project = tmp_path / "proj"
    project.mkdir()
    (project / "x.py").write_text("import os\n" + HIGH_LINE, encoding="utf-8")
    proc = _hook(_post("x.py", project), home=tmp_path)
    assert "potential security finding" in _context(proc)


def test_custom_rules_load_from_event_cwd_not_process_cwd(tmp_path):
    project = tmp_path / "proj"
    (project / ".claude").mkdir(parents=True)
    rules = {"patterns": [{"rule_name": "zzz-custom", "substrings": ["MARKER_TOKEN"]}]}
    (project / ".claude" / "security-patterns.json").write_text(json.dumps(rules), encoding="utf-8")
    target = project / "x.py"
    target.write_text("value = 'MARKER_TOKEN'\n", encoding="utf-8")
    proc = _hook(_post(str(target), project), home=tmp_path)
    assert "zzz-custom" in _context(proc)


def test_edit_event_without_a_path_is_silent_and_clean(tmp_path):
    proc = _hook(_post(None, tmp_path), home=tmp_path)
    assert _context(proc) == ""
    assert "HOOK-ERROR" not in proc.stderr


def test_edit_without_a_reachable_scanner_is_silent_and_clean(tmp_path, scannerless_hook):
    target = tmp_path / "x.py"
    target.write_text(HIGH_LINE, encoding="utf-8")
    proc = _hook(_post(str(target), tmp_path), home=tmp_path, hook=scannerless_hook)
    assert _context(proc) == ""
    assert "HOOK-ERROR" not in proc.stderr


# --- Commit gate and switches -----------------------------------------------------


def test_git_dash_c_with_quoted_path_containing_spaces_selects_that_repo(tmp_path):
    repo = _committed_repo(tmp_path, "ok.py", "a = 1\n", repo_name="my repo")
    (repo / "bad.py").write_text("import os\n" + HIGH_LINE, encoding="utf-8")
    _git(repo, "add", "bad.py")
    event = {
        "hook_event_name": "PreToolUse",
        "tool_name": "Bash",
        "tool_input": {"command": f'git -C "{repo}" ' + "commit -m x"},
        "cwd": str(tmp_path),
    }
    proc = _hook(event, home=tmp_path)
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout)["hookSpecificOutput"]["permissionDecision"] == "deny"


def test_git_dir_env_cannot_hide_staged_finding_in_target_repo(tmp_path):
    clean = _committed_repo(tmp_path, "ok.py", "a = 1\n", repo_name="clean")
    dirty = _committed_repo(tmp_path, "ok.py", "a = 1\n", repo_name="dirty")
    (dirty / "bad.py").write_text("import os\n" + HIGH_LINE, encoding="utf-8")
    _git(dirty, "add", "bad.py")
    event = {
        "hook_event_name": "PreToolUse",
        "tool_name": "Bash",
        "tool_input": {"command": "git " + "commit -m x"},
        "cwd": str(dirty),
    }
    proc = _hook(
        event,
        home=tmp_path,
        env_extra={"GIT_DIR": str(clean / ".git"), "GIT_WORK_TREE": str(clean)},
    )
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout)["hookSpecificOutput"]["permissionDecision"] == "deny"


def _commit_event() -> dict:
    return {"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": "git " + "commit -m x"}}


def test_skip_override_is_quiet_unless_debugging(tmp_path):
    quiet = _hook(_commit_event(), home=tmp_path, env_extra={"VEXJOY_SECURITY_REVIEW_SKIP": "1"})
    assert quiet.returncode == 0
    assert quiet.stderr == ""
    loud = _hook(
        _commit_event(),
        home=tmp_path,
        env_extra={"VEXJOY_SECURITY_REVIEW_SKIP": "1", "CLAUDE_HOOKS_DEBUG": "1"},
    )
    assert "Bypassed" in loud.stderr


def test_disable_switch_is_quiet_unless_debugging(tmp_path):
    quiet = _hook(_commit_event(), home=tmp_path, env_extra={"VEXJOY_SECURITY_REVIEW_DISABLE": "1"})
    assert quiet.returncode == 0
    assert quiet.stderr == ""
    loud = _hook(
        _commit_event(),
        home=tmp_path,
        env_extra={"VEXJOY_SECURITY_REVIEW_DISABLE": "1", "CLAUDE_HOOKS_DEBUG": "1"},
    )
    assert "Disabled" in loud.stderr


def test_unrecognised_event_exits_zero(tmp_path):
    proc = _hook({"hook_event_name": "SessionStart"}, home=tmp_path)
    assert proc.returncode == 0
    assert proc.stdout == ""
