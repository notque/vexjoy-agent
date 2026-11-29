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


class TestReviewHardeningRegressions:
    def test_strict_hostname_repo_and_credential_url_validation(self, capsys: pytest.CaptureFixture[str]) -> None:
        gh = FakeGh()
        client = PRW.GhClient(runner=gh)

        # Credential-in-URL rejected before calling gh pr view.
        assert PRW.parse_pr_url("https://user:pass@github.com/octo/repo/pull/42") is None
        assert PRW.parse_pr_url("https://token@github.com/octo/repo/pull/42") is None
        with pytest.raises(ValueError):
            PRW.resolve_target(
                "https://user:pass@github.com/octo/repo/pull/42",
                repo_arg=None,
                hostname_arg=None,
                client=client,
            )

        # Flag-like hostnames rejected in resolve_target, GhClient, and CLI main.
        for bad_host in ("-H", "--hostname", "bad host", "user@github.com", "github.com:99999"):
            with pytest.raises(ValueError):
                PRW.resolve_target("42", repo_arg="octo/repo", hostname_arg=bad_host, client=client)
            with pytest.raises(ValueError):
                client.api_json("repos/octo/repo/pulls/42", hostname=bad_host)
            assert PRW.main(["--pr", "42", "--repo", "octo/repo", f"--hostname={bad_host}"]) == 2

        # Traversal, flag-like, and userinfo repo names rejected before gh pr view.
        for bad_repo in ("owner/..", "../repo", "./repo", "-evil/repo", "owner/-repo", "user@host/repo"):
            with pytest.raises(ValueError):
                PRW.resolve_target("42", repo_arg=bad_repo, hostname_arg=None, client=client)
            assert PRW.parse_pr_url(f"https://github.com/{bad_repo}/pull/42") is None

        # None of the invalid inputs ever invoked gh.
        assert gh.calls == []
        assert "pr-wait:" in capsys.readouterr().err

    def test_pagination_collects_page_two_comments_reviews_and_check_runs(self, tmp_path: Path) -> None:
        gh = FakeGh()
        _configure_base_repo(gh)

        page1_runs = [
            {"id": i, "name": f"check-{i}", "status": "completed", "conclusion": "success"} for i in range(1, 101)
        ]
        page2_runs = [
            {
                "id": 101,
                "name": "page2-failing-check",
                "status": "completed",
                "conclusion": "failure",
                "html_url": "https://github.com/octo/repo/actions/runs/101",
            }
        ]
        gh.on(
            "repos/octo/repo/commits/aaaa1111bbbb2222/check-runs?per_page=100&page=1",
            {"total_count": 101, "check_runs": page1_runs},
        )
        gh.on(
            "repos/octo/repo/commits/aaaa1111bbbb2222/check-runs?per_page=100&page=2",
            {"total_count": 101, "check_runs": page2_runs},
        )

        # 100 self comments on page 1 + 1 human comment on page 2.
        page1_comments = [
            {"id": i, "user": {"login": "alice"}, "body": f"note {i}", "html_url": f"https://example/{i}"}
            for i in range(1, 101)
        ]
        page2_comments = [
            {
                "id": 201,
                "user": {"login": "reviewer2"},
                "body": "Page 2 comment needs fix",
                "html_url": "https://example/201",
            }
        ]
        gh.on("repos/octo/repo/issues/42/comments?per_page=100&page=1", page1_comments)
        gh.on("repos/octo/repo/issues/42/comments?per_page=100&page=2", page2_comments)

        # 100 self reviews on page 1 + 1 CHANGES_REQUESTED review on page 2.
        page1_reviews = [
            {"id": i, "user": {"login": "alice"}, "state": "COMMENTED", "body": "", "html_url": f"https://example/r{i}"}
            for i in range(1, 101)
        ]
        page2_reviews = [
            {
                "id": 301,
                "user": {"login": "reviewer3"},
                "state": "CHANGES_REQUESTED",
                "body": "Page 2 review blocker",
                "html_url": "https://example/r301",
            }
        ]
        gh.on("repos/octo/repo/pulls/42/reviews?per_page=100&page=1", page1_reviews)
        gh.on("repos/octo/repo/pulls/42/reviews?per_page=100&page=2", page2_reviews)

        w, out, _err, _ = _make_watcher(tmp_path, gh, once=True)
        assert w.run() == 1
        text = out.getvalue()
        assert "CHECKS_FAILED #42" in text and "page2-failing-check" in text
        assert "REVIEW_COMMENT #42 reviewer2: Page 2 comment needs fix" in text
        assert "CHANGES_REQUESTED #42 reviewer3: Page 2 review blocker" in text

    def test_reset_state_does_not_delete_active_watcher_state_when_locked(self, tmp_path: Path) -> None:
        gh = FakeGh()
        _configure_base_repo(
            gh,
            check_runs=[{"id": 1, "name": "ci", "status": "completed", "conclusion": "success"}],
            issue_comments=[
                {
                    "id": 701,
                    "user": {"login": "bob"},
                    "body": "Initial review comment",
                    "html_url": "https://example/701",
                }
            ],
        )
        w1, _, _, _ = _make_watcher(tmp_path, gh, once=True)
        assert w1.run() == 1
        assert w1.state_path.exists()
        original_text = w1.state_path.read_text(encoding="utf-8")
        assert "ic:701" in original_text

        lock1 = PRW.PerPRLock(w1.lock_path)
        lock1.acquire()
        try:
            w2, out2, err2, _ = _make_watcher(tmp_path, gh, once=True, reset_state=True)
            assert w2.run() == 2
            assert out2.getvalue() == ""
            assert "already holds" in err2.getvalue()
            assert w1.state_path.exists()
            assert w1.state_path.read_text(encoding="utf-8") == original_text
        finally:
            lock1.release()

    def test_fetch_required_checks_url_encodes_base_ref_and_does_not_cache_transient_error(
        self, tmp_path: Path
    ) -> None:
        gh = FakeGh()
        _configure_base_repo(
            gh,
            base_ref="release/v1.0",
            pr_payload=_make_pr_payload(base_ref="release/v1.0"),
            check_runs=[{"id": 1, "name": "lint", "status": "completed", "conclusion": "success"}],
        )
        encoded = "release%2Fv1.0"
        # First poll: rulesets fails with persistent 500 (5 attempts -> GhError), protection 404.
        # Second poll: rulesets succeeds and reports required check "req-ci".
        gh.on_sequence(
            f"repos/octo/repo/rules/branches/{encoded}",
            [
                ("", 1, "HTTP 500 Internal Server Error"),
                ("", 1, "HTTP 500 Internal Server Error"),
                ("", 1, "HTTP 500 Internal Server Error"),
                ("", 1, "HTTP 500 Internal Server Error"),
                ("", 1, "HTTP 500 Internal Server Error"),
                (
                    [
                        {
                            "type": "required_status_checks",
                            "parameters": {"required_status_checks": [{"context": "req-ci"}]},
                        }
                    ],
                    0,
                    "",
                ),
            ],
        )
        gh.on(
            f"repos/octo/repo/branches/{encoded}/protection/required_status_checks",
            "",
            returncode=1,
            stderr="HTTP 404 Not Found",
        )

        w, _out, err, _ = _make_watcher(tmp_path, gh, once=True)
        first = w.fetch_required_checks("release/v1.0")
        assert first == set()
        assert "release/v1.0" not in w._required_cache
        assert "could not read branch rulesets" in err.getvalue()

        second = w.fetch_required_checks("release/v1.0")
        assert second == {"req-ci"}
        assert w._required_cache["release/v1.0"] == {"req-ci"}
        assert any(f"rules/branches/{encoded}" in " ".join(cmd) for cmd in gh.calls)
        assert any(f"branches/{encoded}/protection/required_status_checks" in " ".join(cmd) for cmd in gh.calls)

    def test_startup_failure_conclusion_maps_to_fail(self, tmp_path: Path) -> None:
        gh = FakeGh()
        _configure_base_repo(
            gh,
            check_runs=[
                {
                    "id": 12,
                    "name": "workflow-syntax",
                    "status": "completed",
                    "conclusion": "startup_failure",
                    "html_url": "https://github.com/octo/repo/actions/runs/12",
                }
            ],
        )
        w, out, _err, _ = _make_watcher(tmp_path, gh, once=True)
        assert w.run() == 1
        assert "CHECKS_FAILED #42" in out.getvalue()
        assert "workflow-syntax" in out.getvalue()

    def test_force_pushed_base_sha_404_logs_warning_and_advances_state(self, tmp_path: Path) -> None:
        gh = FakeGh()
        _configure_base_repo(
            gh,
            pr_payload=_make_pr_payload(base_sha="oldbase11"),
            check_runs=[{"id": 1, "name": "ci", "status": "completed", "conclusion": "success"}],
            pr_files=[{"filename": "src/auth.py"}],
        )
        w1, _, _, _ = _make_watcher(tmp_path, gh, once=True)
        assert w1.run() == 0

        gh.on("repos/octo/repo/pulls/42", _make_pr_payload(base_sha="newbase22"))
        gh.on("repos/octo/repo/compare/oldbase11...newbase22", "", returncode=1, stderr="HTTP 404 Not Found")
        w2, out2, err2, _ = _make_watcher(tmp_path, gh, once=True)
        assert w2.run() == 0
        assert "READY #42" in out2.getvalue()
        assert "force-pushed" in err2.getvalue()
        saved = json.loads(w2.state_path.read_text(encoding="utf-8"))
        assert saved["base_sha"] == "newbase22"

    def test_explicit_gating_and_advisory_bots_override_default_ignore_bots(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        gh = FakeGh()
        _configure_base_repo(
            gh,
            check_runs=[{"id": 1, "name": "ci", "status": "completed", "conclusion": "success"}],
            issue_comments=[
                {
                    "id": 10,
                    "user": {"login": "github-actions[bot]"},
                    "body": "Security scan failed",
                    "html_url": "https://example/10",
                },
                {
                    "id": 11,
                    "user": {"login": "codecov[bot]"},
                    "body": "Coverage 95%",
                    "html_url": "https://example/11",
                },
            ],
        )
        w, out, _err, _ = _make_watcher(
            tmp_path,
            gh,
            once=True,
            gating_bots={"github-actions[bot]"},
            advisory_bots={"codecov[bot]"},
        )
        assert w.run() == 1
        text = out.getvalue()
        assert "REVIEW_COMMENT #42 github-actions[bot]: Security scan failed" in text
        assert "ADVISORY_COMMENT #42 codecov[bot]: Coverage 95%" in text

        # Verify CLI main() subtracts explicit gating/advisory bots from DEFAULT_IGNORE_BOTS.
        captured: dict[str, Any] = {}

        class FakeWatcher:
            def __init__(self, cfg: Any) -> None:
                captured["config"] = cfg

            def run(self) -> int:
                return 0

        monkeypatch.setattr(PRW, "PRWatcher", FakeWatcher)
        rc = PRW.main(
            [
                "--pr",
                "42",
                "--repo",
                "octo/repo",
                "--gating-bot",
                "github-actions[bot]",
                "--advisory-bot",
                "codecov",
                "--once",
            ]
        )
        assert rc == 0
        assert "github-actions[bot]" not in captured["config"].ignore_bots
        assert "codecov[bot]" not in captured["config"].ignore_bots
        assert "dependabot[bot]" in captured["config"].ignore_bots

    def test_per_pr_lock_cleans_up_on_post_lock_error(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        lock_path = tmp_path / "fail.lock"
        lock1 = PRW.PerPRLock(lock_path)

        def boom() -> int:
            raise RuntimeError("simulated pid error")

        with monkeypatch.context() as m:
            m.setattr(PRW.os, "getpid", boom)
            with pytest.raises(RuntimeError, match="simulated pid error"):
                lock1.acquire()
        assert lock1._handle is None

        # Lock must have been released and handle closed so a second acquire succeeds.
        lock2 = PRW.PerPRLock(lock_path)
        lock2.acquire()
        lock2.release()
