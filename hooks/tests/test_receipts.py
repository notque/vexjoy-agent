"""Tests for hooks/receipts.py and hooks/lib/receipts_lib.py (offline; temp git repos and a temp HOME)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

HOOKS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HOOKS / "lib"))
import receipts_lib as rl

HOOK = HOOKS / "receipts.py"


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout


@pytest.fixture
def repo(tmp_path):
    r = tmp_path / "proj"
    r.mkdir()
    _git(r, "init", "-q")
    _git(r, "config", "user.email", "t@t")
    _git(r, "config", "user.name", "t")
    _git(r, "config", "commit.gpgsign", "false")
    (r / "app.py").write_text("x = 1\n")
    (r / "README.md").write_text("hi\n")
    _git(r, "add", "-A")
    _git(r, "commit", "-qm", "init")
    return r


# ---------- outcome parsing ----------


@pytest.mark.parametrize(
    ("cmd", "out", "ok", "kinds"),
    [
        ("python3 -m pytest -q", "8 passed in 1.07s", True, {"test": "passed"}),
        ("nice -n 10 pytest tests -q 2>&1 | tail -3", "1 failed, 7 passed in 1s", True, {"test": "failed"}),
        ("pytest -q", "no tests ran in 0.01s", True, {}),  # zero tests proves nothing
        ("go test ./...", "ok  \tpkg\t0.1s\n", True, {"test": "passed"}),
        ("go test ./...", "?   \tpkg\t[no test files]\n", True, {}),
        ("go test ./...", "--- FAIL: TestX\nFAIL\tpkg\n", False, {"test": "failed"}),
        ("cargo test", "test result: ok. 4 passed; 0 failed; 0 ignored", True, {"test": "passed"}),
        ("ruff check .", "All checks passed!", True, {"lint": "passed"}),
        ("ruff format --check .", "Would reformat: a.py\n1 file would be reformatted", False, {"lint": "failed"}),
        ("tsc --noEmit", "", True, {"typecheck": "passed"}),  # single check: its exit is its own
        ("tsc --noEmit | tail", "", True, {}),  # the pipe hides tsc's exit
        ("ruff check -q && ruff format --check .", "3 files already formatted", True, {"lint": "passed"}),
        ("pytest a && pytest b", "1 passed\n1 passed", True, {}),  # two runs, one output
        ("echo pytest", "pytest", True, {}),
    ],
)
def test_parse_outcomes(cmd, out, ok, kinds):
    assert rl.parse_outcomes(cmd, out, ok)["kinds"] == kinds


def test_truncated_and_background_are_not_statable():
    r = rl.parse_outcomes("pytest -q", "... [1200 lines truncated] ...\n3 passed", True)
    assert r["kinds"] == {} and r["not_statable"] == {"pytest": "truncated"}
    assert rl.parse_outcomes("pytest -q", "3 passed", True, background=True)["kinds"] == {}


# ---------- fingerprints ----------


def test_changed_since_sees_edits_by_any_tool(repo):
    (repo / "app.py").write_text("x = 2\n")  # dirty at the run
    fp = rl.fingerprint(repo)
    assert rl.changed_since(fp) == []
    _git(repo, "commit", "-qam", "same content committed")
    assert rl.changed_since(fp) == []  # committing unchanged content is not a change
    (repo / "app.py").write_text("x = 3\n")  # a plain write, as Bash or a subagent would do
    (repo / "new.py").write_text("y = 1\n")
    (repo / "README.md").write_text("docs\n")
    assert sorted(rl.changed_since(fp)) == ["README.md", "app.py", "new.py"]
    assert [p for p in rl.changed_since(fp) if rl.is_code(p)] == ["app.py", "new.py"]


def test_fingerprint_outside_repo(tmp_path):
    assert rl.fingerprint(tmp_path) is None


# ---------- claims and leaks ----------


def test_claim_sentences_skip_negations_ci_and_code():
    text = "All 11 tests pass.\nI didn't run the linter, so lint is not clean.\nCI checks passed.\n```\n3 passed\n```"
    assert rl.claim_sentences(text) == [("test", "All 11 tests pass.")]


def _receipt(repo: Path, kind: str, outcome: str) -> dict:
    return {"ts": 1.0, "cmd": f"{kind}-cmd", "kinds": {kind: outcome}, "fp": rl.fingerprint(repo)}


def test_check_claims_states(repo):
    root = rl.repo_root(repo)
    passed = [_receipt(repo, "test", "passed")]
    assert rl.check_claims("Tests pass.", [], root) == []
    assert rl.check_claims("Tests pass.", passed, root)[0]["state"] == "observed"
    assert rl.check_claims("Lint is clean.", passed, root)[0]["state"] == "not established"
    (repo / "app.py").write_text("x = 9\n")
    stale = rl.check_claims("Tests pass.", passed, root)[0]
    assert stale["state"] == "stale" and stale["changed"] == ["app.py"]
    failed = [*passed, _receipt(repo, "test", "failed")]
    assert rl.check_claims("Tests pass.", failed, root)[0]["state"] == "contradicted"


def test_path_leaks():
    leaks = rl.path_leaks("see /home/alice/proj/a.py and ~/x and alice", home="/home/alice")
    assert leaks == ["/home/alice/proj/a.py", "username 'alice'"]
    assert rl.path_leaks("src/a.py and ~/x", home="/home/alice") == []


def test_outgoing_text(tmp_path):
    (tmp_path / "body.md").write_text("Tests pass.")
    assert rl.outgoing_text("gh pr create --title T --body-file body.md", str(tmp_path)) == (
        "pr create",
        "T\nTests pass.",
    )
    assert rl.outgoing_text("git add -A && git commit -m 'fixed it'", ".") == ("commit", "fixed it")
    assert rl.outgoing_text("gh pr view 3", ".") is None
    assert rl.outgoing_text("git status", ".") is None


def test_last_assistant_text_and_probe(tmp_path):
    t = tmp_path / "t.jsonl"
    rows = [
        {"type": "assistant", "message": {"id": "m1", "content": [{"type": "text", "text": "old"}]}},
        {"type": "user", "message": {"content": "hi"}},
        {"type": "assistant", "message": {"id": "m2", "content": [{"type": "text", "text": "Tests pass."}]}},
        {"type": "assistant", "message": {"id": "m2", "content": [{"type": "tool_use", "name": "Bash"}]}},
        {"type": "brand-new-record"},
    ]
    t.write_text("\n".join(json.dumps(r) for r in rows))
    got = rl.read_tail(t)
    assert rl.last_assistant_text(got) == "Tests pass."
    assert rl.unknown_record_types(got) == {"brand-new-record": 1}


# ---------- the hook, end to end ----------


def _hook(home: Path, payload: dict) -> subprocess.CompletedProcess:
    env = {**os.environ, "HOME": str(home), "USERPROFILE": str(home)}
    env.pop("VEXJOY_RECEIPTS_DISABLE", None)
    return subprocess.run(
        [sys.executable, str(HOOK)], input=json.dumps(payload), capture_output=True, text=True, env=env, timeout=30
    )


def _post(home, repo, cmd, out, failed=False):
    ev = "PostToolUseFailure" if failed else "PostToolUse"
    payload = {"hook_event_name": ev, "tool_name": "Bash", "session_id": "s1", "cwd": str(repo)}
    payload["tool_input"] = {"command": cmd}
    if failed:
        payload["error"] = out
    else:
        payload["tool_response"] = {"stdout": out, "stderr": "", "interrupted": False}
    return _hook(home, payload)


def test_hook_records_and_advises_before_commit(tmp_path, repo):
    home = tmp_path / "home"
    home.mkdir()
    assert _post(home, repo, "pytest -q", "3 passed in 0.1s").returncode == 0
    store = home / ".claude" / "state" / "receipts" / "s1.jsonl"
    assert json.loads(store.read_text().splitlines()[0])["kinds"] == {"test": "passed"}

    pre = {"hook_event_name": "PreToolUse", "tool_name": "Bash", "session_id": "s1", "cwd": str(repo)}
    pre["tool_input"] = {"command": "git commit -am 'tests pass'"}
    assert _hook(home, pre).stdout == ""  # nothing changed since the passing run: silent

    (repo / "app.py").write_text("x = 5\n")
    out = _hook(home, pre)
    ctx = json.loads(out.stdout)["hookSpecificOutput"]["additionalContext"]
    assert "app.py" in ctx and "changed after the last passing run" in ctx and 'claim "tests pass"' in ctx

    _post(home, repo, "pytest -q", "1 failed, 2 passed", failed=True)
    ctx = json.loads(_hook(home, pre).stdout)["hookSpecificOutput"]["additionalContext"]
    assert "the last run failed" in ctx


def test_hook_flags_path_leak_without_receipts(tmp_path, repo):
    home = tmp_path / "home"
    home.mkdir()
    pre = {"hook_event_name": "PreToolUse", "tool_name": "Bash", "session_id": "s2", "cwd": str(repo)}
    pre["tool_input"] = {"command": f"git commit -m 'see {home}/notes.txt'"}
    ctx = json.loads(_hook(home, pre).stdout)["hookSpecificOutput"]["additionalContext"]
    assert "local paths" in ctx


def test_stop_rewakes_once_on_stale_claim(tmp_path, repo):
    home = tmp_path / "home"
    home.mkdir()
    _post(home, repo, "pytest -q", "3 passed")
    stop = {"hook_event_name": "Stop", "session_id": "s1", "cwd": str(repo), "stop_hook_active": False}
    stop["last_assistant_message"] = "Done. All tests pass."
    assert _hook(home, stop).returncode == 0  # claim matches the records
    (repo / "app.py").write_text("x = 7\n")
    first = _hook(home, stop)
    assert first.returncode == 2 and "app.py" in first.stderr
    assert _hook(home, stop).returncode == 0  # same message: no second rewake


def test_stop_silent_without_receipts_and_when_disabled(tmp_path, repo):
    home = tmp_path / "home"
    home.mkdir()
    stop = {"hook_event_name": "Stop", "session_id": "s9", "cwd": str(repo), "last_assistant_message": "Tests pass."}
    assert _hook(home, stop).returncode == 0
    _post(home, repo, "pytest -q", "1 failed", failed=True)
    env = {**os.environ, "HOME": str(home), "USERPROFILE": str(home), "VEXJOY_RECEIPTS_DISABLE": "1"}
    stop["session_id"] = "s1"
    p = subprocess.run([sys.executable, str(HOOK)], input=json.dumps(stop), capture_output=True, text=True, env=env)
    assert p.returncode == 0


def test_hook_ignores_non_check_commands(tmp_path, repo):
    home = tmp_path / "home"
    home.mkdir()
    _post(home, repo, "ls -la", "total 0")
    assert not (home / ".claude" / "state" / "receipts" / "s1.jsonl").exists()


# ---------- other harnesses ----------


def test_last_assistant_text_reads_codex_and_antigravity_transcripts():
    codex = [
        {"type": "session_meta", "payload": {}},
        {"type": "response_item", "payload": {"type": "message", "role": "assistant", "content": [
            {"type": "output_text", "text": "old"}]}},
        {"type": "response_item", "payload": {"type": "message", "role": "assistant", "content": [
            {"type": "output_text", "text": "All tests pass."}]}},
        {"type": "event_msg", "payload": {"type": "token_count"}},
    ]  # fmt: skip
    assert rl.transcript_format(codex) == "codex"
    assert rl.last_assistant_text(codex) == "All tests pass."
    assert rl.unknown_record_types(codex) == {}
    agy = [
        {"step_index": 1, "type": "USER_INPUT", "source": "USER_EXPLICIT", "content": "fix it"},
        {"step_index": 2, "type": "PLANNER_RESPONSE", "source": "MODEL", "content": "Lint is clean.", "tool_calls": []},
        {"step_index": 3, "type": "GENERIC", "source": "MODEL", "content": "tool output"},
        {"step_index": 4, "type": "PLANNER_RESPONSE", "source": "MODEL", "tool_calls": [{}]},
    ]
    assert rl.transcript_format(agy) == "antigravity"
    assert rl.last_assistant_text(agy) == "Lint is clean."
    assert rl.unknown_record_types(agy) == {}


def _adapter(home: Path, adapter: str, args: list[str], payload: dict) -> dict:
    env = {**os.environ, "HOME": str(home), "USERPROFILE": str(home), "VEXJOY_AGY_DEFERRED_DIR": str(home / "q")}
    env.pop("VEXJOY_RECEIPTS_DISABLE", None)
    p = subprocess.run(
        [sys.executable, str(HOOKS / adapter), "--hook", str(HOOK), *args],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
    )
    assert p.returncode == 0, p.stderr
    return json.loads(p.stdout or "{}")


def test_codex_adapter_records_failure_by_exit_code_and_blocks_stop(tmp_path, repo):
    home = tmp_path / "home"
    home.mkdir()
    base = {"session_id": "cx1", "cwd": str(repo), "transcript_path": None}
    post = {**base, "hook_event_name": "PostToolUse", "tool_name": "Bash", "tool_input": {"command": "ruff check ."}}
    post["tool_response"] = {"output": "", "exit_code": 1}
    args = ["--event", "PostToolUse", "--matcher", "Bash", "--mode", "native", "--failure-policy", "open"]
    _adapter(home, "codex-hook-adapter.py", args, post)
    row = json.loads((home / ".claude/state/receipts/cx1.jsonl").read_text().splitlines()[-1])
    assert row["kinds"] == {"lint": "failed"}

    stop = {**base, "hook_event_name": "Stop", "stop_hook_active": False, "last_assistant_message": "Lint is clean."}
    args = ["--event", "Stop", "--matcher", "", "--mode", "stop", "--failure-policy", "open"]
    out = _adapter(home, "codex-hook-adapter.py", args, stop)
    assert out.get("decision") == "block" and "lint" in out.get("reason", "")


def test_antigravity_adapter_records_advises_and_continues_stop(tmp_path, repo):
    home = tmp_path / "home"
    home.mkdir()
    base = {"conversationId": "agy1", "workspacePaths": [str(repo)]}
    post = {**base, "toolCall": {"name": "run_command", "args": {"CommandLine": "python3 -m pytest -q"}}}
    post["toolResult"] = {"output": "4 passed in 0.2s", "exitCode": 0}
    assert _adapter(home, "agy-hook-adapter.py", ["--event", "PostToolUse", "--matcher", "run_command"], post) == {}
    row = json.loads((home / ".claude/state/receipts/agy1.jsonl").read_text().splitlines()[-1])
    assert row["kinds"] == {"test": "passed"}

    (repo / "app.py").write_text("x = 9\n")
    pre = {**base, "toolCall": {"name": "run_command", "args": {"CommandLine": "git commit -am 'tests pass'"}}}
    out = _adapter(home, "agy-hook-adapter.py", ["--event", "PreToolUse", "--matcher", "run_command"], pre)
    assert out == {"decision": "allow"}
    queued = "".join(p.read_text() for p in (home / "q").rglob("*") if p.is_file())
    assert "[receipts]" in queued and "app.py" in queued  # delivered on the next PreInvocation

    transcript = tmp_path / "transcript.jsonl"
    rows = [{"step_index": 5, "type": "PLANNER_RESPONSE", "source": "MODEL", "content": "Done, all tests pass."}]
    transcript.write_text("\n".join(json.dumps(r) for r in rows))
    stop = {**base, "transcriptPath": str(transcript), "continuationActive": False}
    out = _adapter(home, "agy-hook-adapter.py", ["--event", "Stop"], stop)
    assert out.get("decision") == "continue" and "app.py" in out.get("reason", "")
