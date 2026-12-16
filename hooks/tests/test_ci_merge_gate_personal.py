"""ci-merge-gate: personal repos merge on local tests; work repos and forks keep the CI gate."""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

HOOK = str(Path(__file__).resolve().parent.parent / "ci-merge-gate.py")
PENDING = '[{"name": "ci", "state": "PENDING", "bucket": "pending"}]'
FAILING = '[{"name": "ci", "state": "FAILURE", "bucket": "fail"}]'
CLEAN = '{"mergeStateStatus": "CLEAN", "mergeable": "MERGEABLE"}'
DIRTY = '{"mergeStateStatus": "DIRTY", "mergeable": "CONFLICTING"}'


def _fake_gh(tmp: Path, repo_json: str | None, checks: str, merge_state: str) -> str:
    bin_dir = tmp / "bin"
    bin_dir.mkdir(exist_ok=True)
    gh = bin_dir / "gh"
    gh.write_text(
        "#!/usr/bin/env python3\n"
        "import sys\n"
        "a = sys.argv[1:]\n"
        f"REPO, CHECKS, STATE = {repo_json!r}, {checks!r}, {merge_state!r}\n"
        "if a[:2] == ['repo', 'view'] and '--json' in a:\n"
        "    if REPO is None:\n"
        "        sys.exit(1)\n"
        "    print(REPO); sys.exit(0)\n"
        "if a[:2] == ['pr', 'checks']:\n"
        "    print(CHECKS); sys.exit(0)\n"
        "if a[:2] == ['pr', 'view'] and any('mergeStateStatus' in x for x in a):\n"
        "    print(STATE); sys.exit(0)\n"
        "sys.stderr.write('fake gh: unexpected %r\\n' % (a,)); sys.exit(2)\n"
    )
    gh.chmod(gh.stat().st_mode | stat.S_IEXEC)
    return str(bin_dir)


def _run(
    tmp_path: Path,
    *,
    repo_json: str | None,
    checks: str = PENDING,
    merge_state: str = CLEAN,
    env: dict[str, str] | None = None,
    command: str = "gh pr merge 7 --squash",
) -> tuple[str | None, str]:
    full = {k: v for k, v in os.environ.items() if k not in {"CI_MERGE_GATE_BYPASS", "VEXJOY_PERSONAL_REPO_CI"}}
    full["VEXJOY_GH_ACCOUNT"] = "me"
    full["HOME"] = str(tmp_path)
    full["CLAUDE_LEARNING_DIR"] = str(tmp_path / "learning")
    full["PATH"] = _fake_gh(tmp_path, repo_json, checks, merge_state) + os.pathsep + full.get("PATH", "")
    full.update(env or {})
    proc = subprocess.run(
        [sys.executable, HOOK],
        input=json.dumps({"tool_name": "Bash", "tool_input": {"command": command}}),
        capture_output=True,
        text=True,
        env=full,
        timeout=30,
    )
    assert proc.returncode == 0
    decision = None
    for line in proc.stdout.splitlines():
        if line.strip().startswith("{"):
            decision = json.loads(line).get("hookSpecificOutput", {}).get("permissionDecision") or decision
    return decision, proc.stderr


MINE = '{"nameWithOwner": "Me/project", "isFork": false}'


def test_personal_repo_merges_while_ci_pending(tmp_path: Path) -> None:
    decision, err = _run(tmp_path, repo_json=MINE, checks=PENDING)
    assert decision != "deny"
    assert "personal repo" in err


def test_personal_repo_merges_while_ci_failing(tmp_path: Path) -> None:
    decision, _ = _run(tmp_path, repo_json=MINE, checks=FAILING)
    assert decision != "deny"


def test_personal_repo_still_blocks_merge_conflicts(tmp_path: Path) -> None:
    decision, _ = _run(tmp_path, repo_json=MINE, merge_state=DIRTY)
    assert decision == "deny"


def test_personal_repo_still_blocks_admin(tmp_path: Path) -> None:
    decision, _ = _run(tmp_path, repo_json=MINE, command="gh pr merge 7 --admin")
    assert decision == "deny"


@pytest.mark.parametrize(
    "repo_json",
    [
        '{"nameWithOwner": "work-org/project", "isFork": false}',  # work org
        '{"nameWithOwner": "me/project", "isFork": true}',  # my fork of someone else's repo
        '{"nameWithOwner": "me/project"}',  # fork status unknown
        None,  # lookup failed
        "not json",
    ],
)
def test_non_personal_repos_keep_ci_gate(tmp_path: Path, repo_json: str | None) -> None:
    decision, _ = _run(tmp_path, repo_json=repo_json, checks=PENDING)
    assert decision == "deny"


def test_require_env_keeps_ci_gate_on_personal_repo(tmp_path: Path) -> None:
    decision, _ = _run(tmp_path, repo_json=MINE, env={"VEXJOY_PERSONAL_REPO_CI": "require"})
    assert decision == "deny"


def test_no_configured_account_keeps_ci_gate(tmp_path: Path) -> None:
    decision, _ = _run(tmp_path, repo_json=MINE, env={"VEXJOY_GH_ACCOUNT": ""})
    assert decision == "deny"
