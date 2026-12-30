"""check-message-style.py: replayed on real subjects from this repo's history."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lib.script_loader import load_script_module

style = load_script_module(Path(__file__).resolve().parents[1] / "check-message-style.py", "check_message_style")

SCRIPT = Path(__file__).resolve().parents[1] / "check-message-style.py"


def _cli(flag: str, text: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(SCRIPT), flag, "-"], input=text, capture_output=True, text=True)


@pytest.mark.parametrize(
    ("subject", "finding"),
    [
        ("feat(decisions): switch default Gemini Decisions model to gemini-decision-2 (#1247)", "type prefix"),
        ("docs(decisions): add measured Gemini vs Jev routing (#1221)", "type prefix"),
        ("Make craftsmanship part of normal delivery (#1238)", "lowercase"),
        ("A stale lock stopped the queue", "lowercase"),
        ("Don't lose the lock", "lowercase"),
        ("Re-ran the map", "lowercase"),
        ("Fixed: the map", "lowercase"),
        ("I removed the lock", "lowercase"),
        ("Fixed, tested, and landed the map", "lowercase"),
        ("Fix private-name checks for PowerShell repository paths (#1216)", "lowercase"),
        ("fixed the stale routing map.", "trailing period"),
        ("Fix", "lowercase"),
        *(
            (f"{kind}: changed it", "type prefix")
            for kind in ["feat", "fix", "doc", "docs", "chore", "refactor", "test", "tests"]
        ),
        *((f"{kind}!: changed it", "type prefix") for kind in ["ci", "perf", "style", "build", "revert"]),
    ],
)
def test_past_mistakes_are_blocked(subject: str, finding: str) -> None:
    for flag in ("--message-file", "--title-file"):
        res = _cli(flag, subject + "\n\nBody text.\n")
        assert res.returncode == 1
        assert finding in res.stderr


@pytest.mark.parametrize(
    "subject",
    [
        "made do always print the skill list before it picks (#1273)",
        "AGENTS.md now names one place for commit style",
        "CI runs the title check",
        "Merge pull request #1205 from someone/fix/colab-large-uploads",
        "squash! Fix: a thing.",
        "fixup! Fix: a thing.",
        "amend! Fix: a thing.",
        'Reapply "Fix: a thing."',
        'Revert "made do always print the skill list"',
        "fixup! fixed the map",
        "squash! Fix the map",
        "amend! Fix the map",
        'Reapply "Fix the map"',
        "fixed: the colon is part of the sentence",
    ],
)
def test_good_and_generated_subjects_pass(subject: str) -> None:
    assert _cli("--message-file", subject + "\n").returncode == 0


def test_git_comment_lines_are_not_the_subject() -> None:
    assert _cli("--message-file", "# Please enter the message\n\nfixed it\n").returncode == 0
    assert _cli("--message-file", "\nFix it\n").returncode == 1


def test_only_a_blocked_message_prints_the_example() -> None:
    assert "fixed the stale routing map" in _cli("--message-file", "Fix it\n").stderr
    assert _cli("--message-file", "fixed it\n").stderr == ""


@pytest.mark.parametrize("subject", ["Fixed/updated it", "Added(again) it", "feat:added it", "Merge the two parsers"])
def test_no_way_around_with_punctuation_or_merge(subject: str) -> None:
    assert style.style_findings(subject)


@pytest.mark.parametrize("subject", ["A/B tests ran", "C++ parser fixed", "Merge branch 'x'", "Merge tag 'v1'"])
def test_names_and_git_subjects_pass(subject: str) -> None:
    assert not style.style_findings(subject)
