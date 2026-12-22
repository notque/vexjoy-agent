#!/usr/bin/env python3
"""Tests for the operator-context-detector SessionStart hook.

The personal profile used to tell every session "Full autonomy. No approval
gates.", which contradicts the approval rules AGENTS.md reserves for the
user (B-12 / I-02). It now grants autonomy within branch
safety and the AGENTS.md approval rules.

Run with: python3 -m pytest hooks/tests/test_operator_context_detector.py -v
"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

HOOK_PATH = Path(__file__).resolve().parent.parent / "operator-context-detector.py"

spec = importlib.util.spec_from_file_location("operator_context_detector", HOOK_PATH)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

_FALSE_CLAIMS = ("No approval gates", "Full autonomy", "No additional approval steps required")


def test_personal_summary_keeps_the_claude_md_approval_rules() -> None:
    injection = mod.get_profile_injection("personal", "default")
    first_line = injection.splitlines()[0]
    assert first_line.startswith("[operator-context] Profile: personal — ")
    assert "branch safety" in first_line
    assert "AGENTS.md approval rules" in first_line
    for claim in _FALSE_CLAIMS:
        assert claim not in injection
    assert injection.splitlines()[1] == "[operator-context] Detection: default"


def test_unknown_profile_falls_back_to_the_personal_summary() -> None:
    personal = mod.get_profile_injection("personal", "x").splitlines()[0].split(" — ", 1)[1]
    unknown = mod.get_profile_injection("mystery", "OPERATOR_PROFILE=mystery").splitlines()[0]
    assert unknown == f"[operator-context] Profile: mystery — {personal}"


def test_personal_guidance_names_the_user_approval_reservation() -> None:
    guidance = mod.PROFILE_GUIDANCE["personal"]
    for claim in _FALSE_CLAIMS:
        assert claim not in guidance
    assert "AGENTS.md" in guidance
    assert "never commit to main" in guidance


@pytest.mark.skipif(Path("/.dockerenv").exists(), reason="a container is always the ci profile")
def test_hook_injects_the_personal_summary(tmp_path: Path) -> None:
    env = {k: v for k, v in os.environ.items() if k not in ("CI", "GITHUB_ACTIONS", "GITLAB_CI", "PRODUCTION")}
    env.update({"HOME": str(tmp_path), "OPERATOR_PROFILE": "personal", "PROTECTED_ORGS": ""})
    result = subprocess.run(
        [sys.executable, str(HOOK_PATH)],
        input=json.dumps({"hook_event_name": "SessionStart", "source": "startup"}),
        capture_output=True,
        text=True,
        env=env,
        cwd=tmp_path,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    context = json.loads(result.stdout)["hookSpecificOutput"]["additionalContext"]
    assert context.startswith("[operator-context] Profile: personal — ")
    assert "AGENTS.md approval rules" in context
    assert "No approval gates" not in context


@pytest.mark.parametrize("branch", ["production", "release/2026.11"])
def test_worktree_gitdir_pointer_detects_production_branch(tmp_path: Path, monkeypatch, branch: str) -> None:
    main_git = tmp_path / "main" / ".git"
    wt_gitdir = main_git / "worktrees" / "wt1"
    wt_gitdir.mkdir(parents=True)
    (wt_gitdir / "HEAD").write_text(f"ref: refs/heads/{branch}\n", encoding="utf-8")
    (wt_gitdir / "commondir").write_text("../..\n", encoding="utf-8")

    wt_dir = tmp_path / "wt1"
    wt_dir.mkdir()
    (wt_dir / ".git").write_text(f"gitdir: {wt_gitdir}\n", encoding="utf-8")

    monkeypatch.chdir(wt_dir)
    monkeypatch.delenv("PRODUCTION", raising=False)
    assert mod._read_git_branch() == branch
    assert mod.detect_production_context() == f"branch={branch}"


def test_worktree_and_deep_directory_use_the_repo_remote(tmp_path: Path, monkeypatch) -> None:
    main = _repo(tmp_path, "git@github.com:acme-corp/service.git")
    git = ["git", "-C", str(main), "-c", "user.name=t", "-c", "user.email=t@example.com"]
    subprocess.run([*git, "commit", "-q", "--allow-empty", "-m", "x"], check=True)
    subprocess.run([*git, "worktree", "add", "-q", str(tmp_path / "wt")], check=True)
    deep = tmp_path / "wt" / "a" / "b" / "c" / "d" / "e"
    deep.mkdir(parents=True)
    monkeypatch.chdir(deep)
    monkeypatch.setenv("PROTECTED_ORGS", "acme-corp")
    kind, org, _ = mod.classify_repo(Path.cwd())
    assert (kind, org) == ("work", "acme-corp")


def _repo(tmp_path: Path, url: str | None, upstream: str | None = None) -> Path:
    repo = tmp_path / "repo"
    subprocess.run(["git", "init", "-q", "-b", "feat", str(repo)], check=True)
    for name, target in (("origin", url), ("upstream", upstream)):
        if target:
            subprocess.run(["git", "-C", str(repo), "remote", "add", name, target], check=True)
    return repo


@pytest.mark.skipif(Path("/.dockerenv").exists(), reason="a container is always the ci profile")
@pytest.mark.parametrize(
    ("url", "upstream", "profile"),
    [
        ("git@github.com:me/app.git", None, "personal"),
        ("git@github.com:me/app.git", "https://github.com/someone/app.git", "other"),
        ("https://github.com/acme/app.git", None, "work"),
        ("git@git.acme.example:team/app.git", None, "work"),
        ("https://github.com/stranger/app.git", None, "other"),
        (None, None, "personal"),
    ],
)
def test_session_gets_only_the_facts_of_its_own_profile(
    tmp_path: Path, url: str | None, upstream: str | None, profile: str
) -> None:
    home, facts = tmp_path / "home", tmp_path / "facts"
    (home / ".claude" / "vexjoy").mkdir(parents=True)
    facts.mkdir()
    for kind in ("personal", "work"):
        (facts / f"{kind}.md").write_text(f"{kind} fact", encoding="utf-8")
    config = {"github_account": "me", "work_orgs": ["acme", "acme.example"], "profile_dir": str(facts)}
    (home / ".claude" / "vexjoy" / "config.json").write_text(json.dumps(config), encoding="utf-8")
    drop = ("CI", "GITHUB_ACTIONS", "GITLAB_CI", "PRODUCTION", "OPERATOR_PROFILE", "VEXJOY_GH_ACCOUNT")
    env = {k: v for k, v in os.environ.items() if k not in drop} | {"HOME": str(home), "USERPROFILE": str(home)}
    result = subprocess.run(
        [sys.executable, str(HOOK_PATH)],
        input="{}",
        capture_output=True,
        text=True,
        env=env,
        cwd=_repo(tmp_path, url, upstream),
        timeout=30,
    )
    context = json.loads(result.stdout)["hookSpecificOutput"]["additionalContext"]
    assert context.startswith(f"[operator-context] Profile: {profile} — ")
    assert {kind for kind in ("personal", "work") if f"{kind} fact" in context} == {profile} - {"other"}


def test_long_facts_are_cut_and_say_so(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "work.md").write_text("x" * 9000, encoding="utf-8")
    monkeypatch.setattr(mod, "read_config", lambda: {"profile_dir": str(tmp_path)})
    assert "[cut at 6000 characters" in mod.read_profile_facts("work")
    assert mod.read_profile_facts("../work") == ""
