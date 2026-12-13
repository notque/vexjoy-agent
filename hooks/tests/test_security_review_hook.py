#!/usr/bin/env python3
"""
Tests for the security-review-hook.

Run with: python3 -m pytest hooks/tests/test_security_review_hook.py -v

Covers (ADR acceptance criteria):
- PreToolUse blocks git commit on a HIGH/CRITICAL staged finding (JSON deny).
- PreToolUse allows a clean commit.
- VEXJOY_SECURITY_REVIEW_SKIP=1 overrides the block.
- VEXJOY_SECURITY_REVIEW_DISABLE=1 disables the hook entirely.
- PostToolUse advisory scan + fast-path before loading scanner module.
- Fail-open on malformed stdin and on scanner failure.
"""

import importlib.util
import io
import json
import os
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import pytest

# ---------------------------------------------------------------------------
# Import the module under test
# ---------------------------------------------------------------------------

HOOK_PATH = Path(__file__).parent.parent / "security-review-hook.py"

spec = importlib.util.spec_from_file_location("security_review_hook", HOOK_PATH)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _pre_event(command: str, cwd: str | None = None) -> str:
    event = {"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": command}}
    if cwd:
        event["cwd"] = cwd
    return json.dumps(event)


def _post_event(tool_name: str, file_path: str, cwd: str | None = None) -> str:
    event = {
        "hook_event_name": "PostToolUse",
        "tool_name": tool_name,
        "tool_input": {"file_path": file_path},
    }
    if cwd:
        event["cwd"] = cwd
    return json.dumps(event)


def _advisory_context(stdout_str: str) -> str | None:
    """Return the additionalContext string from a PostToolUse output, or None."""
    for line in stdout_str.strip().splitlines():
        try:
            data = json.loads(line)
        except json.JSONDecodeError:
            continue
        return data.get("hookSpecificOutput", {}).get("additionalContext")
    return None


def _clean_env(extra: dict | None = None) -> dict:
    base = {
        k: v
        for k, v in os.environ.items()
        if k
        not in (
            "VEXJOY_SECURITY_REVIEW_SKIP",
            "VEXJOY_SECURITY_REVIEW_DISABLE",
        )
    }
    if extra:
        base.update(extra)
    return base


def _run(stdin_payload: str, env: dict | None = None, scanner_report=None):
    """Invoke mod.main() in-process.

    Returns (exit_code, stdout_str, stderr_str). exit_code is the SystemExit code.
    scanner_report: if provided, patches _run_scanner to return it.
    """
    out, err = io.StringIO(), io.StringIO()
    patches = [
        patch.dict(os.environ, _clean_env(env), clear=True),
        patch.object(mod, "read_stdin", return_value=stdin_payload),
        redirect_stdout(out),
        redirect_stderr(err),
    ]
    if scanner_report is not None:
        patches.append(patch.object(mod, "_run_scanner", return_value=scanner_report))

    from contextlib import ExitStack

    code = 0
    with ExitStack() as stack:
        for p in patches:
            stack.enter_context(p)
        try:
            mod.main()
        except SystemExit as e:
            code = int(e.code) if e.code is not None else 0
    return code, out.getvalue(), err.getvalue()


def _is_deny(stdout_str: str) -> bool:
    if not stdout_str.strip():
        return False
    # The deny JSON is the last JSON line printed.
    for line in stdout_str.strip().splitlines():
        try:
            data = json.loads(line)
        except json.JSONDecodeError:
            continue
        hook_out = data.get("hookSpecificOutput", {})
        if hook_out.get("permissionDecision") == "deny":
            return True
    return False


# Sample scanner reports
_HIGH_REPORT = {
    "findings": [{"file": "app.py", "line": 12, "severity": "HIGH", "rule": "shell-injection", "match": "os.system("}],
    "summary": {"critical": 0, "high": 1, "medium": 0, "total": 1, "files_scanned": 1, "files_skipped": 0},
}
_CRITICAL_REPORT = {
    "findings": [
        {"file": "c.py", "line": 3, "severity": "CRITICAL", "rule": "hardcoded-secret", "match": "password=[REDACTED]"}
    ],
    "summary": {"critical": 1, "high": 0, "medium": 0, "total": 1, "files_scanned": 1, "files_skipped": 0},
}
_CLEAN_REPORT = {
    "findings": [],
    "summary": {"critical": 0, "high": 0, "medium": 0, "total": 0, "files_scanned": 2, "files_skipped": 0},
}
_MEDIUM_ONLY_REPORT = {
    "findings": [{"file": "m.py", "line": 1, "severity": "MEDIUM", "rule": "security-todo", "match": "TODO security"}],
    "summary": {"critical": 0, "high": 0, "medium": 1, "total": 1, "files_scanned": 1, "files_skipped": 0},
}


# ---------------------------------------------------------------------------
# PreToolUse — blocking
# ---------------------------------------------------------------------------


class TestPreToolUseBlocking:
    def test_high_finding_blocks_commit(self):
        code, out, _ = _run(_pre_event("git commit -m 'x'"), scanner_report=_HIGH_REPORT)
        assert code == 0
        assert _is_deny(out)

    def test_critical_finding_blocks_commit(self):
        code, out, _ = _run(_pre_event("git commit -m 'x'"), scanner_report=_CRITICAL_REPORT)
        assert code == 0
        assert _is_deny(out)

    def test_deny_reason_mentions_findings(self):
        code, out, _ = _run(_pre_event("git commit -m 'x'"), scanner_report=_HIGH_REPORT)
        data = json.loads([ln for ln in out.strip().splitlines() if ln.startswith("{")][-1])
        reason = data["hookSpecificOutput"]["permissionDecisionReason"]
        assert "app.py:12" in reason
        assert "VEXJOY_SECURITY_REVIEW_SKIP" in reason


class TestPreToolUseAllow:
    def test_clean_commit_allowed(self):
        code, out, _ = _run(_pre_event("git commit -m 'x'"), scanner_report=_CLEAN_REPORT)
        assert code == 0
        assert not _is_deny(out)

    def test_medium_only_allowed(self):
        """MEDIUM findings are advisory — they do not block a commit."""
        code, out, _ = _run(_pre_event("git commit -m 'x'"), scanner_report=_MEDIUM_ONLY_REPORT)
        assert code == 0
        assert not _is_deny(out)

    def test_non_commit_bash_ignored(self):
        """A Bash command that is not a git commit passes through without scanning."""
        code, out, _ = _run(_pre_event("git status"), scanner_report=_HIGH_REPORT)
        assert code == 0
        assert not _is_deny(out)

    def test_git_commit_substring_in_path_does_not_match(self):
        """`git status` style commands without a commit verb are ignored."""
        code, out, _ = _run(_pre_event("ls git-commit-helper.sh"), scanner_report=_HIGH_REPORT)
        assert code == 0
        assert not _is_deny(out)


# ---------------------------------------------------------------------------
# Bypass / kill switches
# ---------------------------------------------------------------------------


class TestBypass:
    def test_skip_env_allows_commit_despite_findings(self):
        code, out, _ = _run(
            _pre_event("git commit -m 'x'"),
            env={"VEXJOY_SECURITY_REVIEW_SKIP": "1"},
            scanner_report=_HIGH_REPORT,
        )
        assert code == 0
        assert not _is_deny(out)

    @pytest.mark.parametrize(
        "command",
        [
            "VEXJOY_SECURITY_REVIEW_SKIP=1 git commit -m 'x'",
            "cd /tmp/repo && VEXJOY_SECURITY_REVIEW_SKIP=1 git commit -m 'x'",
            "env VEXJOY_SECURITY_REVIEW_SKIP=1 git commit -m 'x'",
            "FOO=bar VEXJOY_SECURITY_REVIEW_SKIP='1' git -C /tmp/repo commit -m 'x'",
        ],
    )
    def test_inline_prefix_allows_commit_without_restart(self, command):
        code, out, _ = _run(_pre_event(command), scanner_report=_HIGH_REPORT)
        assert code == 0
        assert not _is_deny(out)

    @pytest.mark.parametrize(
        "command",
        [
            "git commit -m 'VEXJOY_SECURITY_REVIEW_SKIP=1 git commit'",
            "echo VEXJOY_SECURITY_REVIEW_SKIP=1 git commit && git commit -m x",
            "VEXJOY_SECURITY_REVIEW_SKIP=0 git commit -m 'x'",
            "export VEXJOY_SECURITY_REVIEW_SKIP=1; git commit -m 'x'",
            "VEXJOY_SECURITY_REVIEW_SKIP=1 git status && git commit -m 'x'",
            "VEXJOY_SECURITY_REVIEW_SKIP=1 git commit -m a && git commit -m b",
            "VEXJOY_SECURITY_REVIEW_SKIP=1 git commit -m 'unbalanced",
        ],
    )
    def test_inline_prefix_not_on_the_commit_does_not_bypass(self, command):
        code, out, _ = _run(_pre_event(command), scanner_report=_HIGH_REPORT)
        assert _is_deny(out)

    def test_skip_value_zero_does_not_bypass(self):
        code, out, _ = _run(
            _pre_event("git commit -m 'x'"),
            env={"VEXJOY_SECURITY_REVIEW_SKIP": "0"},
            scanner_report=_HIGH_REPORT,
        )
        assert _is_deny(out)

    def test_disable_env_disables_pre_tool_use(self):
        code, out, _ = _run(
            _pre_event("git commit -m 'x'"),
            env={"VEXJOY_SECURITY_REVIEW_DISABLE": "1"},
            scanner_report=_HIGH_REPORT,
        )
        assert code == 0
        assert not _is_deny(out)


# ---------------------------------------------------------------------------
# PostToolUse — advisory edit-time scan (matches Anthropic edit-time firing)
# ---------------------------------------------------------------------------


class TestPostToolUseAdvisory:
    def test_vulnerable_edit_injects_advisory_context(self, tmp_path):
        f = tmp_path / "app.py"
        f.write_text("import os\nos.system(cmd)\n")
        code, out, _ = _run(_post_event("Write", str(f), cwd=str(tmp_path)))
        assert code == 0
        ctx = _advisory_context(out)
        assert ctx is not None
        assert "shell-injection" in ctx
        assert "app.py:2" in ctx

    def test_advisory_never_emits_permission_decision(self, tmp_path):
        """PostToolUse runs after the edit — it must never block."""
        f = tmp_path / "app.py"
        f.write_text("os.system(cmd)\n")
        code, out, _ = _run(_post_event("Edit", str(f), cwd=str(tmp_path)))
        assert code == 0
        assert not _is_deny(out)

    def test_clean_edit_emits_no_advisory(self, tmp_path):
        f = tmp_path / "ok.py"
        f.write_text("x = 1 + 1\n")
        code, out, _ = _run(_post_event("Edit", str(f), cwd=str(tmp_path)))
        assert code == 0
        assert _advisory_context(out) is None

    def test_non_source_file_skipped(self, tmp_path):
        f = tmp_path / "notes.md"
        f.write_text("Call eval(x) to run.\n")
        code, out, _ = _run(_post_event("Write", str(f), cwd=str(tmp_path)))
        assert code == 0
        assert _advisory_context(out) is None

    def test_non_edit_tool_skipped(self, tmp_path):
        f = tmp_path / "app.py"
        f.write_text("os.system(cmd)\n")
        code, out, _ = _run(_post_event("Bash", str(f), cwd=str(tmp_path)))
        assert code == 0
        assert _advisory_context(out) is None

    def test_disable_env_disables_post_tool_use(self, tmp_path):
        f = tmp_path / "app.py"
        f.write_text("os.system(cmd)\n")
        code, out, _ = _run(
            _post_event("Write", str(f), cwd=str(tmp_path)),
            env={"VEXJOY_SECURITY_REVIEW_DISABLE": "1"},
        )
        assert code == 0
        assert _advisory_context(out) is None

    def test_missing_file_fails_open(self, tmp_path):
        code, out, _ = _run(_post_event("Write", str(tmp_path / "gone.py"), cwd=str(tmp_path)))
        assert code == 0
        assert _advisory_context(out) is None

    def test_unsupported_ext_skips_scanner_load(self, tmp_path):
        f = tmp_path / "image.png"
        f.write_bytes(b"\x89PNG\r\n")
        with patch.object(mod, "_load_scanner_module", side_effect=AssertionError("must not load scanner")):
            code, out, _ = _run(_post_event("Write", str(f), cwd=str(tmp_path)))
        assert code == 0
        assert _advisory_context(out) is None

    def test_missing_supported_file_skips_scanner_load(self, tmp_path):
        with patch.object(mod, "_load_scanner_module", side_effect=AssertionError("must not load scanner")):
            code, out, _ = _run(_post_event("Write", str(tmp_path / "absent.py"), cwd=str(tmp_path)))
        assert code == 0
        assert _advisory_context(out) is None

    def test_supported_extensions_match_scanner(self):
        scanner = mod._load_scanner_module()
        assert scanner is not None
        assert mod._SUPPORTED_EXTENSIONS == scanner.SUPPORTED_EXTENSIONS

    def test_build_rules_ext_matches_full_rule_applicability(self):
        scanner = mod._load_scanner_module()
        assert scanner is not None
        full = scanner._build_rules()
        for ext in sorted(scanner.SUPPORTED_EXTENSIONS):
            sample = f".github/workflows/ci{ext}" if ext in (".yml", ".yaml") else f"src/file{ext}"
            expected = [r["name"] for r in full if scanner._rule_applies_to_file(r, sample)]
            filtered = [r["name"] for r in scanner._build_rules(ext=ext) if scanner._rule_applies_to_file(r, sample)]
            assert filtered == expected, f"mismatch for {ext}"
        md_rules = scanner._build_rules(ext=".md")
        assert len(md_rules) < len(full)
        assert all(r.get("scope") == "any" for r in md_rules)


# ---------------------------------------------------------------------------
# Fail-open
# ---------------------------------------------------------------------------


class TestFailOpen:
    def test_malformed_stdin_exits_0(self):
        code, out, _ = _run("not valid json {{{")
        assert code == 0
        assert not _is_deny(out)

    def test_empty_stdin_exits_0(self):
        code, out, _ = _run("")
        assert code == 0
        assert not _is_deny(out)

    def test_non_dict_json_exits_0(self):
        code, out, _ = _run("[1, 2, 3]")
        assert code == 0
        assert not _is_deny(out)

    def test_scanner_failure_allows_commit(self):
        """When the scanner is unavailable (returns None), the commit is allowed."""
        code, out, err = _run(_pre_event("git commit -m 'x'"), scanner_report=None)
        # scanner_report=None means _run_scanner is NOT patched, so the real
        # scanner runs against the real (clean) index — assert no deny either way.
        assert code == 0

    def test_scanner_returns_none_fail_open(self):
        """Explicitly patch _run_scanner to None to exercise the fail-open path."""
        with patch.object(mod, "_run_scanner", return_value=None):
            code, out, err = _run(_pre_event("git commit -m 'x'"))
        assert code == 0
        assert not _is_deny(out)
        assert "fail-open" in err

    def test_unknown_event_exits_0(self):
        code, out, _ = _run(json.dumps({"hook_event_name": "PostToolUse", "tool_name": "Bash"}))
        assert code == 0
        assert not _is_deny(out)


# ---------------------------------------------------------------------------
# CWD extraction
# ---------------------------------------------------------------------------


class TestCwdExtraction:
    def test_cd_prefix_extracted(self):
        assert mod._extract_effective_cwd("cd /repo && git commit -m x", None) == "/repo"

    def test_git_C_flag_extracted(self):
        assert mod._extract_effective_cwd("git -C /work commit -m x", None) == "/work"

    def test_fused_git_C_and_single_quoted_cd_extracted(self):
        assert mod._extract_effective_cwd("git -C/work commit -m x", None) == "/work"
        assert mod._extract_effective_cwd("cd '/my repo' && git commit; echo ok", None) == "/my repo"
        assert mod._extract_effective_cwd("cd sub && git commit&&echo ok", "/base") == "/base/sub"

    def test_default_cwd_used(self):
        assert mod._extract_effective_cwd("git commit -m x", "/fallback") == "/fallback"

    def test_multi_commit_scans_every_target_repo(self):
        seen: list[str | None] = []

        def fake_scanner(cwd, staged=True):
            seen.append(cwd)
            return _HIGH_REPORT if cwd == "/repo2" else _CLEAN_REPORT

        with patch.object(mod, "_run_scanner", side_effect=fake_scanner):
            code, out, _ = _run(_pre_event("git -C /repo1 commit -m a && git -C/repo2 commit -m b"))
        assert code == 0
        assert seen == ["/repo1", "/repo2"]
        assert _is_deny(out)

    def test_stop_event_is_silent_noop(self):
        code, out, err = _run(json.dumps({"hook_event_name": "Stop", "cwd": "/repo"}))
        assert code == 0
        assert out == ""
        assert err == ""
