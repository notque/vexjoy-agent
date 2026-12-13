"""Tests for hooks/lib/bypass.py: env or inline-prefix hook bypasses."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "lib"))
from bypass import bypass_source, inline_bypass, is_git_subcommand, split_segments

NAME = "DEMO_GATE_BYPASS"


def _commit(words):
    return is_git_subcommand(words, "commit")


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
