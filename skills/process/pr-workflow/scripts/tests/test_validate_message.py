"""Tests for skills/process/pr-workflow/scripts/validate_message.py."""

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1]
REPO_ROOT = SCRIPTS.parents[3]
sys.path.insert(0, str(SCRIPTS))

import validate_state

_spec = importlib.util.spec_from_file_location("validate_message", SCRIPTS / "validate_message.py")
assert _spec and _spec.loader
vm = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(vm)

HOUSE_RULES = "# Rules\n"
CONVENTIONAL_RULES = "# Rules\n\n## Git Commit Style\n\nUse conventional commits.\n"


@pytest.fixture
def fake_repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Point style detection at an instruction file and a list of recent subjects."""

    def build(subjects: list[str], rules: str = HOUSE_RULES) -> None:
        path = tmp_path / "AGENTS.md"
        path.write_text(rules, encoding="utf-8")
        parsed = validate_state.parse_claude_md(path)
        monkeypatch.setattr(validate_state, "validate_claude_md", lambda: parsed)
        log = subprocess.CompletedProcess([], 0, stdout="\n".join(subjects), stderr="")
        monkeypatch.setattr(vm.subprocess, "run", lambda *_args, **_kwargs: log)

    return build


@pytest.mark.parametrize(
    "message",
    [
        "bumped memory limit to 20Gi to unblock wal recovery",
        "fixed the review gate, " + "which also covered long subjects " * 6 + "(#1269)",
        "AGENTS.md now names the merge gate",
        "Merge branch 'main' into topic",
        'Revert "Add a flag."',
    ],
)
def test_house_style_accepts(message: str) -> None:
    result = vm.validate_message(message, style="house")
    assert result["valid"], result["issues"]


@pytest.mark.parametrize(
    "message",
    [
        "feat: added a flag",
        "fix(api)!: dropped the old route",
        "added a flag.",
        "added a flag. (#12)",
        "",
    ],
)
def test_house_style_rejects(message: str) -> None:
    assert not vm.validate_message(message, style="house")["valid"]


@pytest.mark.parametrize("message", ["Added a flag", "Python parser rejected commas"])
def test_house_style_only_warns_on_a_capital(message: str) -> None:
    result = vm.validate_message(message, style="house")
    assert result["valid"]
    assert "lowercase" in result["issues"][0]["message"]


def test_auto_leaves_another_established_style_alone(fake_repo) -> None:
    fake_repo([f"Add parser {n}" for n in range(6)])
    assert vm.detect_style() == "none"
    assert vm.validate_message("Handle empty input in parser")["valid"]


def test_house_style_warns_on_imperative_mood() -> None:
    result = vm.validate_message("add a flag", style="house")
    assert result["valid"]
    assert "past tense" in result["issues"][0]["message"]


@pytest.mark.parametrize("subject", ["feat(api/v2): add route", "fix!: drop old route", "chore: bump deps"])
def test_conventional_style_accepts(subject: str) -> None:
    assert vm.validate_message(subject, style="conventional")["valid"]


def test_conventional_style_rejects_plain_sentence() -> None:
    assert not vm.validate_message("added a flag", style="conventional")["valid"]


def test_this_repos_instructions_do_not_ask_for_conventional_commits() -> None:
    parsed = validate_state.parse_claude_md(REPO_ROOT / "AGENTS.md")
    assert parsed["claude_md_found"]
    assert not parsed["conventional_commits_required"]


def test_auto_follows_the_instruction_file(fake_repo) -> None:
    fake_repo(["added a file"], CONVENTIONAL_RULES)
    result = vm.validate_message("feat(x): add y")
    assert (result["style"], result["valid"]) == ("conventional", True)


def test_auto_follows_a_conventional_history(fake_repo) -> None:
    fake_repo([f"fix: item {n}" for n in range(5)] + ["added a file"])
    assert vm.detect_style() == "conventional"


@pytest.mark.parametrize("subjects", [["fix: only one"], ["added a file"] * 6 + ["fix: item"] * 4, []])
def test_auto_defaults_to_house_style(fake_repo, subjects: list[str]) -> None:
    fake_repo(subjects)
    assert vm.detect_style() == "house"


@pytest.mark.parametrize("style", ["house", "conventional", "none"])
@pytest.mark.parametrize("trailer", ["Co-Authored-By: Claude <x@example.com>", "Claude-Session: abc"])
def test_attribution_is_banned_in_every_style(style: str, trailer: str) -> None:
    assert not vm.validate_message(f"added a flag\n\n{trailer}", style=style)["valid"]


def test_cli_exit_codes(tmp_path: Path) -> None:
    def run(*args: str) -> int:
        command = [sys.executable, str(SCRIPTS / "validate_message.py"), *args]
        return subprocess.run(command, cwd=tmp_path, capture_output=True).returncode

    assert run("--message", "added a flag", "--style", "house") == 0
    assert run("--message", "feat: added a flag", "--style", "house") == 1
    assert run("--message", "feat: added a flag", "--no-conventional") == 0
    assert run() == 2
