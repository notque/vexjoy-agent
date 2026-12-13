"""The per-install GitHub account: hooks/lib/gh_account.py and ``vexinstall gh-account``."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

from vexinstall import ghaccount
from vexinstall.cli import main as cli_main

lib = ghaccount.load_lib()


def _proc(cmd: list[str], rc: int, out: str) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(cmd, rc, stdout=out, stderr="")


def fake_runner(gh: tuple[int, str] | None, git: tuple[int, str] | None):
    """A runner that answers `gh api user` and `git config` from fixed values; None raises OSError."""
    calls: list[list[str]] = []

    def run(cmd: list[str]) -> subprocess.CompletedProcess[str]:
        calls.append(cmd)
        answer = gh if "api" in cmd else git
        if answer is None:
            raise OSError("not installed")
        return _proc(cmd, *answer)

    run.calls = calls  # type: ignore[attr-defined]
    return run


@pytest.fixture(autouse=True)
def _tools_on_path(monkeypatch):
    monkeypatch.setattr(lib.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.delenv(lib.ENV_VAR, raising=False)


@pytest.fixture(autouse=True)
def _shared_lib(monkeypatch):
    monkeypatch.setattr(ghaccount, "load_lib", lambda: lib)


class TestParse:
    @pytest.mark.parametrize(
        ("value", "expected"),
        [
            ("Example-User", ["example-user"]),
            (" a , b ,a", ["a", "b"]),
            (["x", 3, "y"], ["x", "y"]),
            ("-bad,bad-,a--b,ok", ["a--b", "ok"]),
            ("x" * 40, []),
            ("", []),
            (None, []),
            ({"a": 1}, []),
        ],
    )
    def test_parse_accounts(self, value, expected):
        assert lib.parse_accounts(value) == expected


class TestConfiguredAccounts:
    def _write(self, home: Path, data: object) -> None:
        path = lib.config_path(home)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data), encoding="utf-8")

    def test_env_var_wins(self, tmp_path, monkeypatch):
        self._write(tmp_path, {"github_account": "from-config"})
        monkeypatch.setenv(lib.ENV_VAR, "From-Env,second")
        assert lib.configured_accounts(tmp_path) == ["from-env", "second"]

    def test_config_used_when_env_unset(self, tmp_path):
        self._write(tmp_path, {"github_account": "from-config"})
        assert lib.configured_accounts(tmp_path) == ["from-config"]

    def test_invalid_env_falls_back_to_config(self, tmp_path, monkeypatch):
        self._write(tmp_path, {"github_account": "from-config"})
        monkeypatch.setenv(lib.ENV_VAR, " , ")
        assert lib.configured_accounts(tmp_path) == ["from-config"]

    @pytest.mark.parametrize("data", [None, [], {"github_account": 5}, {}])
    def test_no_account(self, tmp_path, data):
        if data is not None:
            self._write(tmp_path, data)
        assert lib.configured_accounts(tmp_path) == []

    def test_malformed_file(self, tmp_path):
        path = lib.config_path(tmp_path)
        path.parent.mkdir(parents=True)
        path.write_text("{oops", encoding="utf-8")
        assert lib.configured_accounts(tmp_path) == []


class TestDetect:
    def test_gh_first(self):
        run = fake_runner((0, "Example-User\n"), (0, "other\n"))
        assert lib.detect_account(run) == ("example-user", "gh api user")
        assert len(run.calls) == 1

    def test_git_when_gh_fails(self):
        run = fake_runner((1, ""), (0, "git-user\n"))
        assert lib.detect_account(run) == ("git-user", "git config github.user")

    def test_git_when_gh_missing(self):
        run = fake_runner(None, (0, "git-user\n"))
        assert lib.detect_account(run)[0] == "git-user"

    def test_nothing(self):
        login, reason = lib.detect_account(fake_runner((1, ""), (1, "")))
        assert login is None and "github.user" in reason


class TestRecord:
    def test_writes_and_resolver_reads_back(self, tmp_path):
        cfg = lib.config_path(tmp_path)
        cfg.parent.mkdir(parents=True)
        cfg.write_text(json.dumps({"engine_targets": ["claude"]}), encoding="utf-8")
        login, status, _ = ghaccount.record_account(tmp_path, run=fake_runner((0, "example-user\n"), None))
        assert (login, status) == ("example-user", "written")
        assert json.loads(cfg.read_text()) == {"engine_targets": ["claude"], "github_account": "example-user"}
        assert cfg.stat().st_mode & 0o077 == 0
        assert lib.configured_accounts(tmp_path) == ["example-user"]

    def test_rerun_refreshes_and_is_idempotent(self, tmp_path):
        ghaccount.record_account(tmp_path, run=fake_runner((0, "old-login\n"), None))
        assert ghaccount.record_account(tmp_path, run=fake_runner((0, "new-login\n"), None))[1] == "written"
        assert lib.configured_accounts(tmp_path) == ["new-login"]
        assert ghaccount.record_account(tmp_path, run=fake_runner((0, "new-login\n"), None))[1] == "unchanged"

    def test_unresolved_keeps_old_value(self, tmp_path):
        ghaccount.record_account(tmp_path, run=fake_runner((0, "example-user\n"), None))
        login, status, _ = ghaccount.record_account(tmp_path, run=fake_runner((1, ""), (1, "")))
        assert (login, status) == ("example-user", "kept")
        assert lib.configured_accounts(tmp_path) == ["example-user"]

    def test_unresolved_with_nothing_stored(self, tmp_path):
        login, status, _ = ghaccount.record_account(tmp_path, run=fake_runner((1, ""), (1, "")))
        assert (login, status) == (None, "unset")
        assert not lib.config_path(tmp_path).exists()

    def test_dry_run_writes_nothing(self, tmp_path):
        login, status, _ = ghaccount.record_account(tmp_path, dry_run=True, run=fake_runner((0, "x-y\n"), None))
        assert (login, status) == ("x-y", "dry-run")
        assert not lib.config_path(tmp_path).exists()


def test_cli_unset_prints_how_to_set(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(lib, "_run", fake_runner((1, ""), (1, "")))
    assert cli_main(["gh-account", "--home", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "no GitHub account found" in out and lib.ENV_VAR in out and "install.sh" in out


def test_cli_writes_account(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(lib, "_run", fake_runner((0, "example-user\n"), None))
    assert cli_main(["gh-account", "--home", str(tmp_path)]) == 0
    assert "written: example-user" in capsys.readouterr().out
    assert lib.configured_accounts(tmp_path) == ["example-user"]
