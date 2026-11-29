"""Tests for scripts/upgrade-diff.py."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "upgrade-diff.py"
_SPEC = importlib.util.spec_from_file_location("upgrade_diff", SCRIPT)
assert _SPEC and _SPEC.loader
ud = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(ud)


def _git(repo: Path, *args: str) -> str:
    res = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=True,
    )
    return res.stdout.strip()


def _init_repo(repo: Path) -> str:
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test User")
    (repo / "skills").mkdir()
    (repo / "scripts").mkdir()
    (repo / "skills" / "alpha.md").write_text("# alpha\n", encoding="utf-8")
    (repo / "scripts" / "tool.py").write_text("x = 1\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "initial")
    return _git(repo, "rev-parse", "HEAD")


@pytest.fixture
def temp_repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path, str]:
    repo = tmp_path / "repo"
    state_file = tmp_path / "state" / "state.json"
    monkeypatch.setattr(ud, "STATE_FILE", state_file)
    first_sha = _init_repo(repo)
    return repo, state_file, first_sha


def test_full_mode_lists_all_components(temp_repo, capsys) -> None:
    repo, _, head_sha = temp_repo
    rc = ud.cmd_diff(full=True, repo_root=repo)
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["mode"] == "full"
    assert out["head_sha"] == head_sha
    assert out["deleted"] == []
    assert out["total_deleted"] == 0
    assert out["total_changed"] == 2
    assert out["changed"]["skills"] == ["skills/alpha.md"]
    assert out["changed"]["scripts"] == ["scripts/tool.py"]


def test_record_writes_state_atomically_and_no_change_reports_zero(temp_repo, capsys) -> None:
    repo, state_file, head_sha = temp_repo
    rc = ud.cmd_record(repo_root=repo)
    assert rc == 0
    rec = json.loads(capsys.readouterr().out)
    assert rec["recorded"] is True
    assert rec["sha"] == head_sha
    assert state_file.is_file()
    stored = json.loads(state_file.read_text(encoding="utf-8"))
    assert stored["last_upgrade_sha"] == head_sha

    rc = ud.cmd_diff(full=False, repo_root=repo)
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["mode"] == "incremental"
    assert out["total_changed"] == 0
    assert out["total_deleted"] == 0


def test_deletion_only_upgrade_counts_in_total_changed(temp_repo, capsys) -> None:
    repo, _, _ = temp_repo
    assert ud.cmd_record(repo_root=repo) == 0
    capsys.readouterr()

    _git(repo, "rm", "skills/alpha.md")
    _git(repo, "commit", "-m", "delete alpha")

    rc = ud.cmd_diff(full=False, repo_root=repo)
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["mode"] == "incremental"
    assert out["deleted"] == ["skills/alpha.md"]
    assert out["total_deleted"] == 1
    assert out["total_changed"] == 1
    assert all(v == [] for v in out["changed"].values())


def test_sha_exists_rejects_non_commit_non_hex_and_flags(temp_repo) -> None:
    repo, _, head_sha = temp_repo
    blob_sha = _git(repo, "rev-parse", "HEAD:skills/alpha.md")
    assert ud._sha_exists(head_sha, repo_root=repo) is True
    assert ud._sha_exists(blob_sha, repo_root=repo) is False
    assert ud._sha_exists("--help", repo_root=repo) is False
    assert ud._sha_exists("not-a-hex-sha", repo_root=repo) is False
    assert ud._sha_exists("abc", repo_root=repo) is False
    assert ud._sha_exists(123, repo_root=repo) is False  # type: ignore[arg-type]


@pytest.mark.parametrize("bad_payload", ["[]", '"just a string"', "42", "{not json"])
def test_read_state_handles_non_dict_and_corrupt_json(tmp_path: Path, monkeypatch, bad_payload: str) -> None:
    state_file = tmp_path / "state.json"
    state_file.write_text(bad_payload, encoding="utf-8")
    monkeypatch.setattr(ud, "STATE_FILE", state_file)
    assert ud._read_state() == {}


def test_non_dict_state_and_blob_sha_fall_back_to_full(temp_repo, capsys) -> None:
    repo, state_file, _ = temp_repo
    state_file.parent.mkdir(parents=True, exist_ok=True)
    blob_sha = _git(repo, "rev-parse", "HEAD:skills/alpha.md")
    state_file.write_text(json.dumps({"last_upgrade_sha": blob_sha}), encoding="utf-8")

    rc = ud.cmd_diff(full=False, repo_root=repo)
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["mode"] == "full"


def test_git_failure_returns_exit_1(tmp_path: Path, monkeypatch, capsys) -> None:
    non_repo = tmp_path / "not-a-repo"
    non_repo.mkdir()
    monkeypatch.setattr(ud, "STATE_FILE", tmp_path / "state.json")

    assert ud.cmd_diff(full=False, repo_root=non_repo) == 1
    assert "error:" in capsys.readouterr().err

    assert ud.cmd_record(repo_root=non_repo) == 1
    assert "error:" in capsys.readouterr().err


def test_git_error_during_diff_returns_exit_1(temp_repo, monkeypatch, capsys) -> None:
    repo, _, head_sha = temp_repo

    def fail_ls_files(*_args, **_kwargs):
        raise subprocess.CalledProcessError(128, ["git", "ls-files"])

    monkeypatch.setattr(ud, "_list_all_components", fail_ls_files)
    rc = ud.cmd_diff(full=True, repo_root=repo)
    assert rc == 1
    assert "error:" in capsys.readouterr().err


def test_cli_repo_root_flag(temp_repo, monkeypatch, capsys) -> None:
    repo, _, _ = temp_repo
    monkeypatch.setattr(sys, "argv", ["upgrade-diff.py", "--full", "--repo-root", str(repo)])
    rc = ud.main()
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["mode"] == "full"
    assert out["total_changed"] == 2
