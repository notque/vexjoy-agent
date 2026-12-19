#!/usr/bin/env python3
"""Decision tests for ci-merge-gate, run end to end against a fake `gh`.

Added from the E2 mutation check. The existing suite never proved that:
- a non-merge command carrying a bypass flag is left alone,
- a merge typed with a double space is still gated,
- the PR number in the merge command picks which PR's checks are read,
- a merge whose checks cannot be read is denied with a reason code unless the
  repo is personal,
- a merge sent through `gh api` follows the same rules.

Run with: python3 -m pytest hooks/tests/test_ci_merge_gate_decisions.py -v
"""

import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

HOOK_PATH = Path(__file__).parent.parent / "ci-merge-gate.py"

ADMIN = "--" + "admin"
FORCE = "--" + "force"

FAKE_GH = """#!/bin/sh
echo "$@" >> "$FAKE_GH_DIR/calls"
pwd >> "$FAKE_GH_DIR/cwds"
if [ "$1 $2" = "pr view" ]; then
  [ -f "$FAKE_GH_DIR/view_out" ] && cat "$FAKE_GH_DIR/view_out"
  [ -f "$FAKE_GH_DIR/view_rc" ] && exit "$(cat "$FAKE_GH_DIR/view_rc")"
  exit 0
fi
if [ "$1 $2" = "pr checks" ]; then
  [ -f "$FAKE_GH_DIR/checks_out" ] && cat "$FAKE_GH_DIR/checks_out"
  [ -f "$FAKE_GH_DIR/checks_err" ] && cat "$FAKE_GH_DIR/checks_err" >&2
  [ -f "$FAKE_GH_DIR/checks_rc" ] && exit "$(cat "$FAKE_GH_DIR/checks_rc")"
  exit 0
fi
if [ "$1 $2" = "repo view" ]; then
  [ -f "$FAKE_GH_DIR/repo_out" ] && cat "$FAKE_GH_DIR/repo_out" && exit 0
  exit 1
fi
if [ "$1 $2" = "api graphql" ]; then
  [ -f "$FAKE_GH_DIR/node_out" ] && cat "$FAKE_GH_DIR/node_out" && exit 0
  exit 1
fi
exit 0
"""
FAILING = json.dumps([{"name": "lint", "state": "FAILURE", "bucket": "fail"}])
PERSONAL = json.dumps({"nameWithOwner": "me/widgets", "isFork": False})


class Gate:
    """Runs the hook with a fake gh whose answers the test sets."""

    def __init__(self, root: Path):
        self.dir = root / "gh"
        self.dir.mkdir()
        bin_dir = root / "bin"
        bin_dir.mkdir()
        gh = bin_dir / "gh"
        gh.write_text(FAKE_GH, encoding="utf-8")
        gh.chmod(0o755)
        self.root = root
        self.bin = bin_dir
        self.path = ""  # overrides PATH when set

    def set(self, name: str, value: str) -> None:
        (self.dir / name).write_text(value, encoding="utf-8")

    def calls(self) -> list[str]:
        path = self.dir / "calls"
        return path.read_text(encoding="utf-8").splitlines() if path.exists() else []

    def cwds(self) -> list[str]:
        path = self.dir / "cwds"
        return path.read_text(encoding="utf-8").splitlines() if path.exists() else []

    def run(self, command: str, *, cwd: str | None = None) -> tuple[bool, str]:
        env = {k: v for k, v in os.environ.items() if k not in ("ALLOW_ADMIN_MERGE", "ALLOW_FORCE_MERGE")}
        env.update({"HOME": str(self.root), "PATH": self.path or f"{self.bin}{os.pathsep}{env.get('PATH', '')}"})
        env["FAKE_GH_DIR"] = str(self.dir)
        env["VEXJOY_GH_ACCOUNT"] = "me" if (self.dir / "repo_out").exists() else ""
        env["CLAUDE_LEARNING_DIR"] = str(self.root / "learning")
        for name in ("VEXJOY_PERSONAL_REPO_CI", "VEXJOY_HOOK_RUNTIME", "CI_MERGE_GATE_BYPASS"):
            env.pop(name, None)
        payload: dict[str, object] = {"tool_name": "Bash", "tool_input": {"command": command}}
        if cwd is not None:
            payload["cwd"] = cwd
        proc = subprocess.run(
            [sys.executable, str(HOOK_PATH)],
            input=json.dumps(payload),
            capture_output=True,
            text=True,
            env=env,
            timeout=60,
            check=False,
        )
        assert proc.returncode == 0, proc.stderr
        denied = False
        if proc.stdout.strip():
            denied = json.loads(proc.stdout)["hookSpecificOutput"]["permissionDecision"] == "deny"
        return denied, proc.stderr

    def reason_codes(self) -> list[str]:
        """sub_rule of every blocked governance row the hook recorded."""
        with sqlite3.connect(self.root / "learning" / "learning.db") as db:
            rows = db.execute("SELECT payload FROM governance_events WHERE blocked = 1").fetchall()
        return [json.loads(row[0]).get("sub_rule", "") for row in rows]


@pytest.fixture
def gate(tmp_path: Path) -> Gate:
    return Gate(tmp_path)


@pytest.mark.parametrize(
    "command",
    [f"git push {FORCE} origin topic", f"echo gh pr view {ADMIN}", f"ls {ADMIN}"],
)
def test_non_merge_command_with_bypass_flag_is_left_alone(gate, command):
    denied, stderr = gate.run(command)
    assert denied is False
    assert "ci-merge-gate" not in stderr
    assert gate.calls() == []


@pytest.mark.parametrize("flag", [ADMIN, FORCE])
def test_double_space_merge_with_bypass_flag_is_denied(gate, flag):
    denied, _ = gate.run(f"gh  pr merge 42 {flag}")
    assert denied is True


def test_merge_number_selects_which_pr_checks_are_read(gate):
    gate.set("checks_out", json.dumps([{"name": "lint", "state": "FAILURE", "bucket": "fail"}]))
    denied, _ = gate.run("gh pr merge 123 --squash --delete-branch")
    assert denied is True
    assert "pr checks 123 --json name,state,bucket" in gate.calls()
    assert not any(call.startswith("pr view") for call in gate.calls())


def test_merge_by_pull_url_reads_that_pr_checks(gate):
    gate.set("checks_out", json.dumps([{"name": "lint", "state": "FAILURE", "bucket": "fail"}]))
    denied, _ = gate.run("gh pr merge https://github.com/acme/widgets/pull/321 --squash")
    assert denied is True
    assert "pr checks 321 --json name,state,bucket -R acme/widgets" in gate.calls()


def test_pending_checks_deny_and_name_the_check(gate):
    gate.set("checks_out", json.dumps([{"name": "unit", "state": "PENDING", "bucket": "pending"}]))
    denied, stderr = gate.run("gh pr merge 7")
    assert denied is True
    assert "CI checks still running: unit" in stderr


def test_passing_checks_allow_the_merge(gate):
    gate.set("checks_out", json.dumps([{"name": "unit", "state": "SUCCESS", "bucket": "pass"}]))
    denied, stderr = gate.run("gh pr merge 7 --squash")
    assert denied is False
    assert "Merge allowed" in stderr


def test_no_checks_reported_allows_quietly(gate):
    gate.set("checks_rc", "1")
    gate.set("checks_err", "no checks reported on the 'topic' branch")
    denied, stderr = gate.run("gh pr merge 7")
    assert denied is False
    assert "WARNING" not in stderr


def test_other_gh_error_denies_and_reports_the_error(gate):
    gate.set("checks_rc", "1")
    gate.set("checks_err", "HTTP 502 bad gateway")
    denied, stderr = gate.run("gh pr merge 7")
    assert denied is True
    assert "Could not fetch CI checks: HTTP 502 bad gateway" in stderr
    assert gate.reason_codes() == ["checks-query-failed"]


@pytest.mark.parametrize("out", ["<html>not json</html>", "", '{"message": "x"}', "[1]"])
def test_unparseable_checks_deny_and_report_it(gate, out):
    gate.set("checks_out", out)
    denied, stderr = gate.run("gh pr merge 7")
    assert denied is True
    assert gate.reason_codes() == ["checks-unparseable"]
    assert "Could not parse CI check results" in stderr
    assert "HOOK-CRASH" not in stderr


def test_unknown_pr_number_denies_and_reports_it(gate):
    gate.set("view_rc", "1")
    denied, stderr = gate.run("gh pr merge --squash")
    assert denied is True
    assert gate.reason_codes() == ["pr-number-unknown"]
    assert "Could not determine PR number" in stderr
    assert "HOOK-CRASH" not in stderr
    assert not any(call.startswith("pr checks") for call in gate.calls())


@pytest.mark.parametrize(
    "command",
    [
        f"gh -R owner/repo pr merge 123 {ADMIN}",
        f"gh --repo owner/repo pr merge 123 {ADMIN}",
        f"gh --repo=owner/repo pr merge 123 {ADMIN}",
        f"gh\tpr\tmerge 123 {ADMIN}",
        f"gh   pr   merge 123 {ADMIN}",
    ],
)
def test_gh_flags_and_whitespace_before_pr_merge_are_gated(gate, command):
    denied, _ = gate.run(command)
    assert denied is True


def test_repo_flag_forwarded_to_pr_view_and_pr_checks(gate):
    gate.set("view_out", "88\n")
    gate.set("checks_out", json.dumps([{"name": "ci", "state": "FAILURE", "bucket": "fail"}]))
    denied, _ = gate.run("gh -R org/proj pr merge --squash")
    assert denied is True
    assert "pr view --json number --jq .number -R org/proj" in gate.calls()
    assert "pr checks 88 --json name,state,bucket -R org/proj" in gate.calls()


def test_cd_and_event_cwd_forwarded_to_gh_subprocesses(gate, tmp_path: Path):
    target_dir = tmp_path / "repo-a"
    target_dir.mkdir()
    gate.set("checks_out", json.dumps([{"name": "ci", "state": "SUCCESS", "bucket": "pass"}]))
    denied, _ = gate.run(f"cd {target_dir} && gh pr merge 42 --squash")
    assert denied is False
    assert gate.calls() == [
        "pr checks 42 --json name,state,bucket",
        "pr view 42 --json mergeStateStatus,mergeable",
    ]
    assert gate.cwds() == [str(target_dir.resolve()), str(target_dir.resolve())]

    target_dir_b = tmp_path / "repo-b"
    target_dir_b.mkdir()
    denied_b, _ = gate.run("gh pr merge 42 --squash", cwd=str(target_dir_b))
    assert denied_b is False
    assert gate.cwds()[-2:] == [str(target_dir_b.resolve()), str(target_dir_b.resolve())]


def test_echo_mentioning_gh_pr_merge_is_ignored(gate):
    denied, stderr = gate.run(f'echo "gh pr merge 123 {ADMIN}"')
    assert denied is False
    assert "ci-merge-gate" not in stderr
    assert gate.calls() == []


def test_missing_gh_denies(gate):
    (gate.bin / "gh").unlink()
    gate.path = str(gate.bin)
    denied, _ = gate.run("gh pr merge 7")
    assert denied is True
    assert gate.reason_codes() == ["gh-missing"]


@pytest.mark.parametrize(
    ("command", "state"),
    [
        ("gh pr merge --squash", {"view_rc": "1"}),
        ("gh pr merge 7", {"checks_rc": "1", "checks_err": "HTTP 502"}),
        ("gh pr merge 7", {"checks_out": "not json"}),
        ("gh api -X PUT repos/me/widgets/pulls/$PR/merge", {}),
    ],
)
def test_personal_repo_is_allowed_when_checks_cannot_be_read(gate, command, state):
    gate.set("repo_out", PERSONAL)
    for name, value in state.items():
        gate.set(name, value)
    denied, _ = gate.run(command)
    assert denied is False


def test_branch_name_selects_that_branch_pr(gate):
    gate.set("view_out", "88\n")
    gate.set("checks_out", FAILING)
    denied, _ = gate.run("gh pr merge topic-a --squash")
    assert denied is True
    assert "pr view topic-a --json number --jq .number" in gate.calls()
    assert "pr checks 88 --json name,state,bucket" in gate.calls()


def test_unreadable_selector_does_not_fall_back_to_the_current_branch(gate):
    gate.set("view_out", "88\n")
    denied, _ = gate.run('gh pr merge "$PR" --squash')
    assert denied is True
    assert gate.reason_codes() == ["pr-number-unknown"]
    assert not any(call.startswith("pr ") for call in gate.calls())


def test_flag_on_a_continued_line_is_seen(gate):
    denied, _ = gate.run(f"gh pr merge 7 \\\n  --squash \\\n  {ADMIN}")
    assert denied is True


def test_heredoc_prose_about_merging_is_left_alone(gate):
    gate.set("view_rc", "1")
    denied, _ = gate.run("cat > notes.md <<'EOF'\ndon't run gh pr merge by hand\nEOF")
    assert denied is False


# --- merges sent through `gh api` ---


@pytest.mark.parametrize(
    "command",
    [
        "gh api -X PUT repos/acme/widgets/pulls/9/merge",
        "gh api --method PUT /repos/acme/widgets/pulls/9/merge -f merge_method=squash",
        "gh api --method=put repos/acme/widgets/pulls/9/merge",
        "gh api -iXPUT repos/acme/widgets/pulls/9/merge --silent",
        "gh api repos/acme/widgets/pulls/9/merge -X PUT > out.json 2>&1",
        "gh api -H 'Accept: x' \\\n  -X PUT \\\n  https://api.github.com/repos/acme/widgets/pulls/9/merge",
        "gh api -X $METHOD repos/acme/widgets/pulls/9/merge",
        "bash -c 'gh api -X PUT repos/acme/widgets/pulls/9/merge'",
    ],
)
def test_rest_merge_reads_that_pr_checks(gate, command):
    gate.set("checks_out", FAILING)
    denied, _ = gate.run(command)
    assert denied is True
    assert "pr checks 9 --json name,state,bucket -R acme/widgets" in gate.calls()


def test_rest_merge_with_repo_placeholders_uses_the_working_directory_repo(gate):
    gate.set("checks_out", FAILING)
    denied, _ = gate.run("gh api -X PUT 'repos/{owner}/{repo}/pulls/9/merge'")
    assert denied is True
    assert "pr checks 9 --json name,state,bucket" in gate.calls()


def test_rest_merge_with_passing_checks_is_allowed(gate):
    gate.set("checks_out", json.dumps([{"name": "unit", "state": "SUCCESS", "bucket": "pass"}]))
    denied, _ = gate.run("gh api -X PUT repos/acme/widgets/pulls/9/merge")
    assert denied is False


def test_rest_merge_with_unreadable_number_is_denied(gate):
    gate.set("view_out", "88\n")
    denied, _ = gate.run("gh api -X PUT repos/acme/widgets/pulls/$PR/merge")
    assert denied is True
    assert gate.reason_codes() == ["pr-number-unknown"]


@pytest.mark.parametrize(
    "command",
    [
        "gh api repos/acme/widgets/pulls/9/merge",
        "gh api repos/acme/widgets/pulls/9 --jq .merge_commit_sha",
        "gh api -X PUT repos/acme/widgets/pulls/9/update-branch",
        "gh api graphql -f query='query{viewer{login}}'",
        "gh api graphql -f query='mutation{addStar(input:{starrableId:\"x\"}){clientMutationId}}'",
        "echo 'gh api -X PUT repos/acme/widgets/pulls/9/merge'",
    ],
)
def test_api_call_that_is_not_a_merge_is_left_alone(gate, command):
    denied, stderr = gate.run(command)
    assert denied is False
    assert "ci-merge-gate" not in stderr
    assert gate.calls() == []


NODE = json.dumps({"data": {"node": {"number": 31, "repository": {"nameWithOwner": "acme/widgets"}}}})
MUTATION = 'mutation{%s(input:{pullRequestId:"PR_abc"}){clientMutationId}}'
VAR_MUTATION = "mutation($id:ID!){mergePullRequest(input:{pullRequestId:$id}){clientMutationId}}"


@pytest.mark.parametrize(
    "command",
    [
        f"gh api graphql -f query='{MUTATION % 'mergePullRequest'}'",
        f"gh api graphql -f query='{MUTATION % 'enablePullRequestAutoMerge'}'",
        f"gh api graphql -F id=PR_abc -f query='{VAR_MUTATION}'",
        f"gh api graphql -F id=PR_abc -F query=@- <<'EOF'\n{VAR_MUTATION}\nEOF",
        "gh api graphql --input q.json",
    ],
)
def test_graphql_merge_reads_the_checks_of_the_named_pr(gate, tmp_path, command):
    body = {"query": VAR_MUTATION, "variables": {"id": "PR_abc"}}
    (tmp_path / "q.json").write_text(json.dumps(body), encoding="utf-8")
    gate.set("node_out", NODE)
    gate.set("checks_out", FAILING)
    denied, _ = gate.run(command, cwd=str(tmp_path))
    assert denied is True
    assert any("id=PR_abc" in call for call in gate.calls())
    assert "pr checks 31 --json name,state,bucket -R acme/widgets" in gate.calls()


def test_graphql_merge_of_an_unresolved_pr_is_not_judged_by_the_current_repo(gate):
    gate.set("repo_out", PERSONAL)
    denied, _ = gate.run(f"gh api graphql -f query='{MUTATION % 'mergePullRequest'}'")
    assert denied is True
    assert gate.reason_codes() == ["pr-number-unknown"]


def test_graphql_merge_on_a_personal_repo_is_allowed(gate):
    gate.set("node_out", NODE.replace("acme", "me"))
    gate.set("repo_out", PERSONAL)
    gate.set("checks_out", FAILING)
    denied, _ = gate.run(f"gh api graphql -f query='{MUTATION % 'mergePullRequest'}'")
    assert denied is False


def test_override_prefix_must_be_on_every_merge(gate):
    gate.set("checks_out", FAILING)
    api = "gh api -X PUT repos/acme/widgets/pulls/9/merge"
    prefix = "CI_MERGE_GATE_" + "BYPASS=1"
    assert gate.run(f"{prefix} {api}")[0] is False
    assert gate.run(f"{prefix} gh pr merge 7 && {api}")[0] is True
