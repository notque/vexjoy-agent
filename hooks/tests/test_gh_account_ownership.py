"""Repo ownership: only the user's own non-fork repositories count as personal."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import gh_account as mod
import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "classify-repo.py"


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.delenv(mod.ENV_VAR, raising=False)
    monkeypatch.delenv(mod.WORK_ENV_VAR, raising=False)
    path = mod.config_path(tmp_path)
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"github_account": "me", "engine_targets": ["claude"]}), encoding="utf-8")
    mod.set_work_orgs("Acme, corp.example", tmp_path)
    return tmp_path


@pytest.mark.parametrize(
    ("url", "kind"),
    [
        ("git@github.com:me/app.git", "personal"),
        ("https://github.com/Me/app", "personal"),
        ("https://user@github.com/me/app.git", "personal"),
        ("ssh://git@ssh.github.com:443/me/app.git", "personal"),
        ("git@github.com:acme/app.git", "work"),
        ("ssh://git@github.corp.example:2222/me/app.git", "work"),
        ("git@corp.example:team/app.git", "work"),
        ("https://github.com/acme-fans/app.git", "other"),
        ("https://notcorp.example/team/app.git", "other"),
        ("https://gitlab.com/me/app.git", "other"),
        ("https://evil.example/github.com/me/app.git", "other"),
        ("git@github-alias:me/app.git", "other"),
        ("https://github.com/", "other"),
        ("git@corp.example:repo.git", "work"),
        ("w:acme/app.git", "work"),
        ("x:me/app.git", "other"),
        ("git@[::1]:me/app.git", "other"),
        ("nonsense", "other"),
        ("/srv/git/app.git", "local"),
        ("C:/work/app.git", "local"),
        ("../app.git", "local"),
        ("file:///srv/app.git", "local"),
    ],
)
def test_kind(home: Path, url: str, kind: str) -> None:
    assert mod.classify_remote(url, home)[0] == kind


MINE, THEIRS, WORK = "git@github.com:me/a.git", "https://github.com/else/a.git", "https://github.com/acme/a.git"


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    path = tmp_path / "clone"
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    return path


@pytest.mark.parametrize(
    ("remotes", "kind"),
    [
        ({}, "local"),
        ({"origin": MINE}, "personal"),
        ({"origin": MINE, "upstream": "git@github.com:me/old.git"}, "personal"),
        ({"origin": MINE, "upstream": THEIRS}, "other"),
        ({"origin": MINE, "upstream": "https://gitlab.com/me/a.git"}, "other"),
        ({"origin": MINE, "upstream": "gh:a"}, "other"),
        ({"origin": MINE, "upstream": "../gone"}, "other"),
        ({"origin": MINE, "someone": THEIRS}, "personal"),
        ({"origin": MINE, "office": WORK}, "work"),
        ({"office": WORK}, "work"),
        ({"fork": THEIRS}, "other"),
        ({"home": MINE}, "personal"),
    ],
)
def test_repo_kind_uses_every_remote_that_matters(home: Path, repo: Path, remotes: dict, kind: str) -> None:
    for name, url in remotes.items():
        _git(repo, "remote", "add", name, url)
    assert mod.classify_repo(repo, home)[0] == kind


def test_push_urls_and_url_rewrites_count(home: Path, repo: Path) -> None:
    _git(repo, "remote", "add", "origin", MINE)
    _git(repo, "remote", "set-url", "--add", "--push", "origin", WORK)
    assert mod.classify_repo(repo, home)[0] == "work"
    _git(repo, "remote", "remove", "origin")
    _git(repo, "remote", "add", "origin", "short:a.git")
    _git(repo, "config", "url.https://github.com/acme/.insteadOf", "short:")
    assert mod.classify_repo(repo, home)[0] == "work"


def test_local_clone_takes_the_kind_of_its_source(home: Path, repo: Path, tmp_path: Path) -> None:
    subprocess.run(["git", "clone", "-q", str(repo), str(tmp_path / "copy")], check=True, capture_output=True)
    assert mod.classify_repo(tmp_path / "copy", home)[0] == "local"
    _git(repo, "remote", "add", "origin", WORK)
    assert mod.classify_repo(tmp_path / "copy", home)[0] == "work"


def test_a_repo_git_cannot_read_is_not_personal(home: Path, repo: Path, tmp_path: Path) -> None:
    (repo / ".git" / "config").write_text("[broken", encoding="utf-8")
    assert mod.classify_repo(repo, home)[0] == "other"
    assert mod.classify_repo(tmp_path, home)[0] == "local"


def test_without_an_account_nothing_is_personal(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(mod.ENV_VAR, raising=False)
    assert mod.classify_remote(MINE, tmp_path)[0] == "other"


def test_env_var_adds_to_the_stored_orgs(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(mod.WORK_ENV_VAR, "extra")
    assert mod.work_orgs(home) == ["acme", "corp.example", "extra"]


def test_storing_orgs_keeps_other_keys_and_refuses_a_broken_file(home: Path) -> None:
    config = mod.config_path(home)
    assert json.loads(config.read_text(encoding="utf-8"))["engine_targets"] == ["claude"]
    config.write_text("{broken", encoding="utf-8")
    with pytest.raises(ValueError):
        mod.set_work_orgs("x", home)
    assert config.read_text(encoding="utf-8") == "{broken"


def test_script_reports_the_pr_workflow_types(home: Path, tmp_path: Path) -> None:
    import os

    env = os.environ | {"HOME": str(home), "USERPROFILE": str(home)}
    repo = tmp_path / "clone"
    subprocess.run(["git", "init", "-q", str(repo)], check=True)

    def kind() -> str:
        cmd = [sys.executable, str(SCRIPT), "--type-only"]
        return subprocess.run(cmd, cwd=repo, env=env, capture_output=True, text=True).stdout.strip()

    assert kind() == "unknown"
    subprocess.run(["git", "-C", str(repo), "remote", "add", "origin", "https://github.com/acme/x.git"], check=True)
    assert kind() == "protected-org"
    subprocess.run(["git", "-C", str(repo), "remote", "set-url", "origin", "https://github.com/else/x.git"], check=True)
    assert kind() == "other"
