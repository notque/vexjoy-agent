"""Unit tests for scripts/pr-wait.py (zero network, hermetic mocks)."""

from __future__ import annotations

import importlib.util
import io
import json
import os
import stat
import subprocess
from pathlib import Path
from typing import Any

import pytest

SCRIPT_PATH = Path(__file__).resolve().parent.parent / "pr-wait.py"


def _load_pr_wait():
    spec = importlib.util.spec_from_file_location("pr_wait_mod", SCRIPT_PATH)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    import sys

    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


PRW = _load_pr_wait()


class FakeGh:
    """Scriptable fake for ``gh`` CLI calls with full call recording."""

    def __init__(self) -> None:
        self.calls: list[list[str]] = []
        self.handlers: dict[str, Any] = {}
        self.sequences: dict[str, list[Any]] = {}

    def on(self, endpoint_substring: str, payload: Any, *, returncode: int = 0, stderr: str = "") -> None:
        self.handlers[endpoint_substring] = (payload, returncode, stderr)

    def on_sequence(self, endpoint_substring: str, items: list[tuple[Any, int, str]]) -> None:
        self.sequences[endpoint_substring] = list(items)

    def __call__(self, cmd: list[str], *, timeout: int = 30) -> subprocess.CompletedProcess[str]:
        self.calls.append(cmd)
        joined = " ".join(cmd)
        # Check longest matching key first so specific endpoints beat prefixes.
        for key in sorted(self.sequences, key=len, reverse=True):
            if key in joined and self.sequences[key]:
                payload, rc, stderr = self.sequences[key].pop(0)
                if not self.sequences[key]:
                    self.handlers[key] = (payload, rc, stderr)
                out = payload if isinstance(payload, str) else json.dumps(payload)
                return subprocess.CompletedProcess(cmd, rc, stdout=out, stderr=stderr)
        for key in sorted(self.handlers, key=len, reverse=True):
            if key in joined:
                payload, rc, stderr = self.handlers[key]
                out = payload if isinstance(payload, str) else json.dumps(payload)
                return subprocess.CompletedProcess(cmd, rc, stdout=out, stderr=stderr)
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr=f"HTTP 404 Not Found: {joined}")


def _make_pr_payload(
    *,
    state: str = "open",
    merged: bool = False,
    head_sha: str = "aaaa1111bbbb2222",
    base_ref: str = "main",
    base_sha: str = "9999000011112222",
    mergeable_state: str = "clean",
    mergeable: bool | None = True,
    author: str = "alice",
    url: str = "https://github.com/octo/repo/pull/42",
) -> dict[str, Any]:
    return {
        "state": state,
        "merged": merged,
        "draft": False,
        "html_url": url,
        "head": {"sha": head_sha},
        "base": {"ref": base_ref, "sha": base_sha},
        "mergeable_state": mergeable_state,
        "mergeable": mergeable,
        "user": {"login": author},
    }


def _configure_base_repo(
    gh: FakeGh,
    *,
    repo: str = "octo/repo",
    pr: int = 42,
    head_sha: str = "aaaa1111bbbb2222",
    base_ref: str = "main",
    pr_payload: dict[str, Any] | None = None,
    rules: list[dict[str, Any]] | None = None,
    protection: dict[str, Any] | None = None,
    check_runs: list[dict[str, Any]] | None = None,
    statuses: list[dict[str, Any]] | None = None,
    reviews: list[dict[str, Any]] | None = None,
    review_comments: list[dict[str, Any]] | None = None,
    issue_comments: list[dict[str, Any]] | None = None,
    pr_files: list[dict[str, Any]] | None = None,
) -> None:
    gh.on(f"repos/{repo}/pulls/{pr}", pr_payload or _make_pr_payload(head_sha=head_sha, base_ref=base_ref))
    if rules is not None:
        gh.on(f"repos/{repo}/rules/branches/{base_ref}", rules)
    else:
        gh.on(f"repos/{repo}/rules/branches/{base_ref}", "", returncode=1, stderr="HTTP 404 Not Found")
    if protection is not None:
        gh.on(f"repos/{repo}/branches/{base_ref}/protection/required_status_checks", protection)
    else:
        gh.on(
            f"repos/{repo}/branches/{base_ref}/protection/required_status_checks",
            "",
            returncode=1,
            stderr="HTTP 404 Not Found",
        )
    gh.on(f"repos/{repo}/commits/{head_sha}/check-runs", {"check_runs": check_runs or []})
    gh.on(f"repos/{repo}/commits/{head_sha}/status", {"state": "success", "statuses": statuses or []})
    gh.on(f"repos/{repo}/pulls/{pr}/reviews", reviews or [])
    gh.on(f"repos/{repo}/pulls/{pr}/comments", review_comments or [])
    gh.on(f"repos/{repo}/issues/{pr}/comments", issue_comments or [])
    gh.on(f"repos/{repo}/pulls/{pr}/files", pr_files or [{"filename": "src/app.py"}])


def _make_watcher(
    tmp_path: Path,
    gh: FakeGh,
    *,
    hostname: str = "github.com",
    repo: str = "octo/repo",
    pr: int = 42,
    once: bool = False,
    json_output: bool = False,
    timeout: int = 120,
    interval: int = 10,
    gating_bots: set[str] | None = None,
    advisory_bots: set[str] | None = None,
    ignore_bots: set[str] | None = None,
    reset_state: bool = False,
) -> tuple[Any, io.StringIO, io.StringIO, list[float]]:
    out = io.StringIO()
    err = io.StringIO()
    clock = [0.0]
    sleeps: list[float] = []

    def fake_sleep(sec: float) -> None:
        sleeps.append(sec)
        clock[0] += sec

    client = PRW.GhClient(hostname=hostname, runner=gh, sleep_fn=fake_sleep, log_fn=lambda m: err.write(m + "\n"))
    cfg = PRW.WatchConfig(
        target=PRW.WatchTarget(hostname=hostname, repo=repo, pr_number=pr),
        interval=interval,
        timeout=timeout,
        once=once,
        gating_bots=gating_bots or set(),
        advisory_bots=advisory_bots or set(),
        ignore_bots=ignore_bots if ignore_bots is not None else set(PRW.DEFAULT_IGNORE_BOTS),
        state_dir=tmp_path / "state",
        json_output=json_output,
        reset_state=reset_state,
    )
    watcher = PRW.PRWatcher(
        cfg,
        client=client,
        sleep_fn=fake_sleep,
        monotonic_fn=lambda: clock[0],
        out_stream=out,
        err_stream=err,
    )
    return watcher, out, err, sleeps


class TestRequiredChecksDiscovery:
    def test_unstarted_required_check_from_ruleset_and_protection_stays_pending(self, tmp_path: Path) -> None:
        gh = FakeGh()
        _configure_base_repo(
            gh,
            rules=[
                {
                    "type": "required_status_checks",
                    "parameters": {"required_status_checks": [{"context": "ruleset-ci"}]},
                }
            ],
            protection={"contexts": ["classic-lint"], "checks": [{"context": "classic-unit"}]},
            # Only 2 of the 3 required checks have reported; classic-unit has not started yet.
            check_runs=[
                {"id": 1, "name": "ruleset-ci", "status": "completed", "conclusion": "success"},
                {"id": 2, "name": "classic-lint", "status": "completed", "conclusion": "success"},
            ],
        )
        watcher, out, _err, _sleeps = _make_watcher(tmp_path, gh, once=True)
        code = watcher.run()
        assert code == 3
        assert "READY" not in out.getvalue()
        assert "CHECKS_GREEN" not in out.getvalue()

    def test_all_required_checks_passing_with_once_exits_zero(self, tmp_path: Path) -> None:
        gh = FakeGh()
        _configure_base_repo(
            gh,
            rules=[
                {
                    "type": "required_status_checks",
                    "parameters": {"required_status_checks": [{"context": "ruleset-ci"}]},
                }
            ],
            protection={"contexts": ["classic-status"]},
            check_runs=[{"id": 1, "name": "ruleset-ci", "status": "completed", "conclusion": "success"}],
            statuses=[{"id": 10, "context": "classic-status", "state": "success"}],
        )
        watcher, out, _err, _sleeps = _make_watcher(tmp_path, gh, once=True)
        code = watcher.run()
        assert code == 0
        lines = out.getvalue().strip().splitlines()
        assert any(line.startswith("CHECKS_GREEN #42") for line in lines)
        assert any(line.startswith("READY #42") for line in lines)

    def test_403_rulesets_gracefully_degrades_to_reported_checks(self, tmp_path: Path) -> None:
        gh = FakeGh()
        _configure_base_repo(
            gh,
            check_runs=[{"id": 1, "name": "ci", "status": "completed", "conclusion": "success"}],
        )
        gh.on("repos/octo/repo/rules/branches/main", "", returncode=1, stderr="HTTP 403 Forbidden")
        gh.on(
            "repos/octo/repo/branches/main/protection/required_status_checks",
            "",
            returncode=1,
            stderr="HTTP 403 Forbidden",
        )
        watcher, out, _err, _sleeps = _make_watcher(tmp_path, gh, once=True)
        assert watcher.run() == 0
        assert "READY #42" in out.getvalue()


class TestStabilityGuardAndPolling:
    def test_requires_two_consecutive_identical_green_polls(self, tmp_path: Path) -> None:
        gh = FakeGh()
        _configure_base_repo(gh)
        # Poll 1: 1 check green. Poll 2: a 2nd check registers (digest changes -> resets).
        # Poll 3: identical 2-check green snapshot -> stable -> READY!
        gh.on_sequence(
            "repos/octo/repo/commits/aaaa1111bbbb2222/check-runs",
            [
                ({"check_runs": [{"id": 1, "name": "lint", "status": "completed", "conclusion": "success"}]}, 0, ""),
                (
                    {
                        "check_runs": [
                            {"id": 1, "name": "lint", "status": "completed", "conclusion": "success"},
                            {"id": 2, "name": "test", "status": "completed", "conclusion": "success"},
                        ]
                    },
                    0,
                    "",
                ),
                (
                    {
                        "check_runs": [
                            {"id": 1, "name": "lint", "status": "completed", "conclusion": "success"},
                            {"id": 2, "name": "test", "status": "completed", "conclusion": "success"},
                        ]
                    },
                    0,
                    "",
                ),
            ],
        )
        watcher, out, _err, sleeps = _make_watcher(tmp_path, gh, once=False, interval=15, timeout=120)
        assert watcher.run() == 0
        assert len(sleeps) == 2
        assert "READY #42" in out.getvalue()

    def test_timeout_exits_three(self, tmp_path: Path) -> None:
        gh = FakeGh()
        _configure_base_repo(
            gh,
            check_runs=[{"id": 1, "name": "ci", "status": "in_progress", "conclusion": None}],
        )
        watcher, out, err, sleeps = _make_watcher(tmp_path, gh, once=False, interval=10, timeout=25)
        assert watcher.run() == 3
        assert out.getvalue() == ""
        assert "timeout" in err.getvalue().lower()
        assert sum(sleeps) == 25.0

    def test_failed_check_emits_checks_failed_and_exits_one(self, tmp_path: Path) -> None:
        gh = FakeGh()
        _configure_base_repo(
            gh,
            check_runs=[
                {
                    "id": 9,
                    "name": "pytest",
                    "status": "completed",
                    "conclusion": "failure",
                    "html_url": "https://github.com/octo/repo/actions/runs/9",
                }
            ],
        )
        watcher, out, _err, _sleeps = _make_watcher(tmp_path, gh, once=True)
        assert watcher.run() == 1
        assert "CHECKS_FAILED #42" in out.getvalue()
        assert "pytest" in out.getvalue()

    def test_merged_pr_exits_zero_and_closed_unmerged_exits_one(self, tmp_path: Path) -> None:
        gh_m = FakeGh()
        _configure_base_repo(gh_m, pr_payload=_make_pr_payload(state="closed", merged=True))
        w_m, out_m, _, _ = _make_watcher(tmp_path / "m", gh_m, once=True)
        assert w_m.run() == 0
        assert "MERGED #42" in out_m.getvalue()

        gh_c = FakeGh()
        _configure_base_repo(gh_c, pr_payload=_make_pr_payload(state="closed", merged=False))
        w_c, out_c, _, _ = _make_watcher(tmp_path / "c", gh_c, once=True)
        assert w_c.run() == 1
        assert "CLOSED #42" in out_c.getvalue()


class TestLockAndStatePersistence:
    def test_duplicate_watcher_lock_exits_two(self, tmp_path: Path) -> None:
        gh = FakeGh()
        _configure_base_repo(
            gh,
            check_runs=[{"id": 1, "name": "ci", "status": "completed", "conclusion": "success"}],
        )
        watcher1, _out1, _err1, _ = _make_watcher(tmp_path, gh, once=True)
        watcher2, out2, err2, _ = _make_watcher(tmp_path, gh, once=True)

        lock1 = PRW.PerPRLock(watcher1.lock_path)
        lock1.acquire()
        try:
            code = watcher2.run()
            assert code == 2
            assert out2.getvalue() == ""
            assert "already holds" in err2.getvalue()
        finally:
            lock1.release()

    def test_seen_comments_deduped_across_restarts_and_posix_permissions(self, tmp_path: Path) -> None:
        gh = FakeGh()
        _configure_base_repo(
            gh,
            check_runs=[{"id": 1, "name": "ci", "status": "completed", "conclusion": "success"}],
            issue_comments=[
                {
                    "id": 701,
                    "user": {"login": "bob"},
                    "body": "Please rename this variable",
                    "html_url": "https://github.com/octo/repo/pull/42#issuecomment-701",
                }
            ],
        )
        # First run reports the comment and exits 1.
        w1, out1, _, _ = _make_watcher(tmp_path, gh, once=True)
        assert w1.run() == 1
        assert "REVIEW_COMMENT #42 bob:" in out1.getvalue()

        if os.name == "posix":
            assert stat.S_IMODE(w1.state_path.parent.stat().st_mode) == 0o700
            assert stat.S_IMODE(w1.state_path.stat().st_mode) == 0o600

        # Second run with same state_dir skips seen comment 701 and exits 0 (READY).
        w2, out2, _, _ = _make_watcher(tmp_path, gh, once=True)
        assert w2.run() == 0
        assert "REVIEW_COMMENT" not in out2.getvalue()
        assert "READY #42" in out2.getvalue()

        # Third run with reset_state=True replays comment 701 again.
        w3, out3, _, _ = _make_watcher(tmp_path, gh, once=True, reset_state=True)
        assert w3.run() == 1
        assert "REVIEW_COMMENT #42 bob:" in out3.getvalue()


class TestBaseOverlapAndMergeConflict:
    def test_base_overlap_emits_event_and_exits_one(self, tmp_path: Path) -> None:
        gh = FakeGh()
        _configure_base_repo(
            gh,
            pr_payload=_make_pr_payload(base_sha="base1111"),
            check_runs=[{"id": 1, "name": "ci", "status": "completed", "conclusion": "success"}],
            pr_files=[{"filename": "src/auth.py"}, {"filename": "src/util.py"}],
        )
        # Seed initial state with base1111.
        w1, _out1, _, _ = _make_watcher(tmp_path, gh, once=True)
        assert w1.run() == 0

        # Base moves to base2222 touching src/auth.py (overlaps PR).
        gh.on("repos/octo/repo/pulls/42", _make_pr_payload(base_sha="base2222"))
        gh.on("repos/octo/repo/compare/base1111...base2222", {"files": [{"filename": "src/auth.py"}]})
        w2, out2, _, _ = _make_watcher(tmp_path, gh, once=True)
        assert w2.run() == 1
        assert "BASE_OVERLAP #42" in out2.getvalue()
        assert "src/auth.py" in out2.getvalue()

    def test_base_move_without_file_overlap_stays_ready(self, tmp_path: Path) -> None:
        gh = FakeGh()
        _configure_base_repo(
            gh,
            pr_payload=_make_pr_payload(base_sha="base1111"),
            check_runs=[{"id": 1, "name": "ci", "status": "completed", "conclusion": "success"}],
            pr_files=[{"filename": "src/auth.py"}],
        )
        w1, _, _, _ = _make_watcher(tmp_path, gh, once=True)
        assert w1.run() == 0

        # Base moves touching unrelated README.md only.
        gh.on("repos/octo/repo/pulls/42", _make_pr_payload(base_sha="base3333"))
        gh.on("repos/octo/repo/compare/base1111...base3333", {"files": [{"filename": "README.md"}]})
        w2, out2, _, _ = _make_watcher(tmp_path, gh, once=True)
        assert w2.run() == 0
        assert "BASE_OVERLAP" not in out2.getvalue()
        assert "READY #42" in out2.getvalue()

    def test_dirty_mergeable_state_emits_merge_conflict(self, tmp_path: Path) -> None:
        gh = FakeGh()
        _configure_base_repo(
            gh,
            pr_payload=_make_pr_payload(mergeable_state="dirty", mergeable=False),
            check_runs=[{"id": 1, "name": "ci", "status": "completed", "conclusion": "success"}],
        )
        w, out, _, _ = _make_watcher(tmp_path, gh, once=True)
        assert w.run() == 1
        assert "MERGE_CONFLICT #42" in out.getvalue()


class TestBotClassificationAndReviews:
    def test_gating_advisory_ignored_and_self_comments(self, tmp_path: Path) -> None:
        gh = FakeGh()
        _configure_base_repo(
            gh,
            pr_payload=_make_pr_payload(author="alice"),
            check_runs=[
                {"id": 1, "name": "ci", "status": "completed", "conclusion": "success"},
                # Advisory bot check failing must not block READY.
                {"id": 2, "name": "advisory-bot", "status": "completed", "conclusion": "failure"},
            ],
            issue_comments=[
                {"id": 1, "user": {"login": "alice"}, "body": "self comment", "html_url": "https://example/1"},
                {
                    "id": 2,
                    "user": {"login": "github-actions[bot]"},
                    "body": "ci summary",
                    "html_url": "https://example/2",
                },
                {"id": 3, "user": {"login": "advisory-bot[bot]"}, "body": "FYI nit", "html_url": "https://example/3"},
            ],
        )
        w, out, _, _ = _make_watcher(
            tmp_path,
            gh,
            once=True,
            advisory_bots={"advisory-bot[bot]"},
        )
        assert w.run() == 0
        text = out.getvalue()
        assert "ADVISORY_COMMENT #42 advisory-bot[bot]: FYI nit" in text
        assert "self comment" not in text
        assert "ci summary" not in text
        assert "READY #42" in text

    def test_gating_bot_and_changes_requested_block(self, tmp_path: Path) -> None:
        gh = FakeGh()
        _configure_base_repo(
            gh,
            check_runs=[{"id": 1, "name": "ci", "status": "completed", "conclusion": "success"}],
            reviews=[
                {
                    "id": 901,
                    "user": {"login": "reviewer"},
                    "state": "CHANGES_REQUESTED",
                    "body": "Fix null check",
                    "html_url": "https://github.com/octo/repo/pull/42#pullrequestreview-901",
                }
            ],
            review_comments=[
                {
                    "id": 902,
                    "user": {"login": "gate-bot[bot]"},
                    "path": "app.py",
                    "line": 12,
                    "body": "Missing timeout",
                    "html_url": "https://github.com/octo/repo/pull/42#discussion_r902",
                }
            ],
        )
        w, out, _, _ = _make_watcher(
            tmp_path,
            gh,
            once=True,
            gating_bots={"gate-bot[bot]"},
        )
        assert w.run() == 1
        text = out.getvalue()
        assert "CHANGES_REQUESTED #42 reviewer: Fix null check" in text
        assert "REVIEW_COMMENT #42 gate-bot[bot] on app.py:12: Missing timeout" in text


class TestGhesJsonAndWindowsSafety:
    def test_ghes_url_extracts_hostname_and_passes_flag_to_gh_api(self, tmp_path: Path) -> None:
        gh = FakeGh()
        client = PRW.GhClient(hostname="github.com", runner=gh)
        target = PRW.resolve_target(
            "https://github.example.corp/team/service/pull/77",
            repo_arg=None,
            hostname_arg=None,
            client=client,
        )
        assert target.hostname == "github.example.corp"
        assert target.repo == "team/service"
        assert target.pr_number == 77
        # Safe key must contain no path separators or colons (Windows-safe).
        assert "/" not in target.safe_key
        assert "\\" not in target.safe_key
        assert ":" not in target.safe_key

        _configure_base_repo(
            gh,
            repo="team/service",
            pr=77,
            pr_payload=_make_pr_payload(url="https://github.example.corp/team/service/pull/77"),
            check_runs=[{"id": 1, "name": "ci", "status": "completed", "conclusion": "success"}],
        )
        w, out, _, _ = _make_watcher(
            tmp_path,
            gh,
            hostname="github.example.corp",
            repo="team/service",
            pr=77,
            once=True,
            json_output=True,
        )
        assert w.run() == 0
        # Verify --hostname github.example.corp was passed to gh api calls.
        assert any("--hostname" in cmd and "github.example.corp" in cmd for cmd in gh.calls)
        # Verify valid JSONL output.
        events = [json.loads(line) for line in out.getvalue().strip().splitlines()]
        assert [e["event"] for e in events] == ["CHECKS_GREEN", "READY"]
        assert all(e["hostname"] == "github.example.corp" and e["pr"] == 77 for e in events)

    def test_resolve_target_from_current_branch_and_utf8_comments(self, tmp_path: Path) -> None:
        gh = FakeGh()
        gh.on(
            "pr view",
            {
                "number": 88,
                "url": "https://github.com/octo/repo/pull/88",
                "baseRefName": "main",
                "headRefOid": "abcd1234",
            },
        )
        client = PRW.GhClient(runner=gh)
        target = PRW.resolve_target(None, repo_arg=None, hostname_arg=None, client=client)
        assert target == PRW.WatchTarget(hostname="github.com", repo="octo/repo", pr_number=88)

        _configure_base_repo(
            gh,
            pr=88,
            check_runs=[{"id": 1, "name": "ci", "status": "completed", "conclusion": "success"}],
            issue_comments=[
                {
                    "id": 500,
                    "user": {"login": "carol"},
                    "body": "Check café path C:\\Users\\dev\\file.py",
                    "html_url": "https://github.com/octo/repo/pull/88#issuecomment-500",
                }
            ],
        )
        w, out, _, _ = _make_watcher(tmp_path, gh, pr=88, once=True, json_output=True)
        assert w.run() == 1
        rec = json.loads(out.getvalue().strip().splitlines()[0])
        assert rec["event"] == "REVIEW_COMMENT"
        assert "café" in rec["message"]
        assert "C:\\Users\\dev\\file.py" in rec["message"]

    def test_cli_validation_errors_exit_two(self, capsys: pytest.CaptureFixture[str]) -> None:
        assert PRW.main(["--interval", "0", "--pr", "1", "--repo", "o/r"]) == 2
        assert PRW.main(["--timeout", "-1", "--pr", "1", "--repo", "o/r"]) == 2
        assert PRW.main(["10", "--pr", "20", "--repo", "o/r"]) == 2
        assert "pr-wait:" in capsys.readouterr().err

    def test_transient_5xx_retries_with_backoff_and_succeeds(self, tmp_path: Path) -> None:
        gh = FakeGh()
        _configure_base_repo(
            gh,
            check_runs=[{"id": 1, "name": "ci", "status": "completed", "conclusion": "success"}],
        )
        gh.on_sequence(
            "repos/octo/repo/pulls/42",
            [
                ("", 1, "HTTP 502 Bad Gateway"),
                (_make_pr_payload(), 0, ""),
            ],
        )
        w, out, err, sleeps = _make_watcher(tmp_path, gh, once=True)
        assert w.run() == 0
        assert sleeps == [2.0]
        assert "retry in 2s" in err.getvalue()
        assert "READY #42" in out.getvalue()

    def test_windows_msvcrt_lock_and_contention(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        calls: list[tuple[int, int]] = []

        class FakeMsvcrt:
            LK_NBLCK = 2
            LK_UNLCK = 0

            @staticmethod
            def locking(_fd: int, mode: int, nbytes: int) -> None:
                calls.append((mode, nbytes))
                if mode == 2 and len(calls) > 1:
                    raise OSError("locked")

        lock_path = tmp_path / "win.lock"
        with monkeypatch.context() as m:
            m.setattr(PRW.os, "name", "nt")
            m.setattr(PRW, "msvcrt", FakeMsvcrt)

            lock1 = PRW.PerPRLock(lock_path)
            lock1.acquire()
            with pytest.raises(PRW.LockError):
                PRW.PerPRLock(lock_path).acquire()
            lock1.release()
        assert calls == [(2, 1), (2, 1), (0, 1)]
