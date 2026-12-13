"""Tests for hooks/lib/bypass.py: env, inline-prefix, and session-grant hook bypasses."""

import json
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "lib"))
from bypass import (
    GRANT_MAX_MINUTES,
    bypass_hint,
    bypass_source,
    gated_by_regex,
    grant_expiry,
    grant_path,
    inline_bypass,
    inline_bypass_check,
    is_git_subcommand,
    split_segments,
)
from git_cmd import GIT_COMMIT_RE

NAME = "DEMO_GATE_BYPASS"


_commit = gated_by_regex(GIT_COMMIT_RE)


def test_split_segments_keeps_quoted_separators():
    assert split_segments("git commit -m 'a && b'; ls") == [["git", "commit", "-m", "a && b"], ["ls"]]


def test_split_segments_splits_newlines():
    assert split_segments("ls\npwd") == [["ls"], ["pwd"]]


def test_split_segments_unbalanced_returns_none():
    assert split_segments("echo 'oops") is None


@pytest.mark.parametrize(
    "command",
    [
        f"{NAME}=1 git commit -m x",
        f"cd /r && {NAME}=1 git commit -m x",
        f"env A=b {NAME}=1 git -C /r commit -m x",
        f'if true; then {NAME}="1" git commit; fi',
    ],
)
def test_inline_prefix_on_gated_segment(command):
    assert inline_bypass(command, NAME, _commit)


@pytest.mark.parametrize(
    "command",
    [
        f"git commit -m '{NAME}=1 git commit'",
        f"echo {NAME}=1 git commit",
        f"export {NAME}=1; git commit -m x",
        f"{NAME}=0 git commit -m x",
        f"{NAME}=1 git status && git commit -m x",
        f"{NAME}=1 git commit -m a && git commit -m b",
        f"{NAME}=1 git commit -m a && sudo git commit -m b",
        f"{NAME}=1",
        "git commit -m x",
    ],
)
def test_inline_prefix_missing_or_misplaced(command):
    assert not inline_bypass(command, NAME, _commit)


def test_no_predicate_any_prefixed_segment_counts():
    assert inline_bypass(f"ls && {NAME}=1 rm -rf build", NAME)
    assert not inline_bypass(f"ls && echo {NAME}=1", NAME)


def test_bypass_source_env_and_inline(monkeypatch):
    monkeypatch.delenv(NAME, raising=False)
    assert bypass_source(NAME, "git commit") is None
    assert bypass_source(NAME, f"{NAME}=1 git commit", _commit) == "inline"
    monkeypatch.setenv(NAME, "1")
    assert bypass_source(NAME, "git commit") == "env"


@pytest.mark.parametrize(
    ("words", "expected"),
    [
        (["git", "commit"], True),
        (["git", "-C", "/r", "-c", "a=b", "commit", "-m", "x"], True),
        (["/usr/bin/git", "--no-pager", "commit"], True),
        (["git", "status"], False),
        (["echo", "git", "commit"], False),
        ([], False),
    ],
)
def test_is_git_subcommand(words, expected):
    assert is_git_subcommand(words, "commit") is expected


def test_check_explains_why_inline_was_ignored():
    ok, why = inline_bypass_check(f"export {NAME}=1; git commit -m x", NAME, _commit)
    assert not ok and "directly before" in why
    ok, why = inline_bypass_check(f"{NAME}=1 git commit -m 'oops", NAME, _commit)
    assert not ok and "could not be parsed" in why
    assert inline_bypass_check("git commit -m x", NAME, _commit) == (False, "")


SID = "session-aaaa1111"
OTHER_SID = "session-bbbb2222"


@pytest.fixture
def grants(tmp_path, monkeypatch):
    """A private grant dir; returns a writer for <dir>/<sid>/<name>.json."""
    monkeypatch.setenv("VEXJOY_BYPASS_GRANT_DIR", str(tmp_path))
    monkeypatch.delenv(NAME, raising=False)

    def write(sid: str = SID, name: str = NAME, expires_in: float = 300) -> Path:
        path = tmp_path / sid / f"{name}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"expires": time.time() + expires_in}), encoding="utf-8")
        return path

    return write


def test_live_grant_is_honored(grants):
    grants()
    assert bypass_source(NAME, session_id=SID) == "grant"
    assert bypass_source(NAME, "git commit -m x", _commit, session_id=SID) == "grant"


def test_grant_for_another_session_is_ignored(grants):
    grants(sid=OTHER_SID)
    assert bypass_source(NAME, session_id=SID) is None


def test_no_session_id_never_reads_a_grant(grants):
    grants()
    assert bypass_source(NAME) is None
    assert bypass_source(NAME, session_id=None) is None


def test_expired_grant_is_ignored(grants):
    grants(expires_in=-1)
    assert bypass_source(NAME, session_id=SID) is None


def test_grant_beyond_the_max_window_is_ignored(grants):
    grants(expires_in=(GRANT_MAX_MINUTES + 5) * 60)
    assert grant_expiry(SID, NAME) is None
    assert bypass_source(NAME, session_id=SID) is None


def test_grant_for_another_name_is_ignored(grants):
    grants(name="OTHER_GATE_BYPASS")
    assert bypass_source(NAME, session_id=SID) is None


@pytest.mark.parametrize("bad_name", ["lowercase_bypass", "PLAN_GATE", "../X_BYPASS", "X_BYPASS/../../Y_BYPASS", ""])
def test_bad_names_have_no_grant_path(grants, bad_name):
    assert grant_path(SID, bad_name) is None
    assert bypass_source(bad_name, session_id=SID) is None


@pytest.mark.parametrize("bad_sid", ["short", "../escape-session", "a/b/cdefghij", "", 12345, None])
def test_bad_session_ids_never_match(grants, bad_sid):
    grants()
    assert bypass_source(NAME, session_id=bad_sid) is None


def test_corrupt_grant_file_is_ignored(grants):
    grants().write_text("not json", encoding="utf-8")
    assert bypass_source(NAME, session_id=SID) is None


def test_env_wins_over_grant(grants, monkeypatch):
    grants()
    monkeypatch.setenv(NAME, "1")
    assert bypass_source(NAME, session_id=SID) == "env"


def test_hint_names_inline_only_for_bash():
    assert f"{NAME}=1" in bypass_hint(NAME, bash=True)
    assert f"{NAME}=1" not in bypass_hint(NAME, bash=False)
    for bash in (True, False):
        assert f"hook-bypass.py grant {NAME}" in bypass_hint(NAME, bash=bash)
