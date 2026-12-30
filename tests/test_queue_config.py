"""The merge queue waits for checks that CI really runs on its branches."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))
from lib.queue_config import UsageError, parse_config


def test_every_required_check_is_a_job_that_runs_on_a_queue_branch() -> None:
    config = json.loads((REPO / ".vexjoy-queue.json").read_text(encoding="utf-8"))
    flow = yaml.safe_load((REPO / ".github/workflows/test.yml").read_text(encoding="utf-8"))
    assert flow[True]["push"]["branches"] == ["queue/**"]
    required = set(config["gate"]["required"])
    assert {"linux", "macos", "windows", "lint", "planted-bugs", "bench-abba"} <= required
    assert required <= set(flow["jobs"]), "a check that never appears would time out every landing"
    for name in required:
        assert "pull_request'" not in str(flow["jobs"][name].get("if", "")), f"{name} skips some events"


def test_the_queue_accepts_this_config_and_its_scripts_exist() -> None:
    config = parse_config((REPO / ".vexjoy-queue.json").read_text(encoding="utf-8"))
    assert config["auto_land"] is True
    for command in (config["setup"], config["presubmit"]):
        for step in command.split(" && "):
            tool, target = step.split()[:2]
            assert tool == "ruff" or (REPO / target).is_file(), step
    assert "planted-bugs" not in config["presubmit"], "GitHub runs it on every landing, and it can take 20 minutes"


COMMAND = {"type": "command", "command": "true", "count_pattern": "([0-9]+) passed"}
GITHUB = {"type": "github", "repo": "o/n", "required": ["linux"]}


def test_a_config_without_optional_keys_gets_the_defaults() -> None:
    config = parse_config(json.dumps({"branch": "main", "gate": GITHUB}))
    assert config == {"branch": "main", "gate": GITHUB, "core": [], "timeout_s": 3600, "auto_land": False}


@pytest.mark.parametrize("limit", [0.5, 1])
def test_optional_keys_are_kept(limit: float) -> None:
    more = {"core": ["a/*"], "timeout_s": limit, "auto_land": True, "setup": "make", "presubmit": "make quick"}
    given = {"branch": "main", "gate": COMMAND, **more}
    assert parse_config(json.dumps(given)) == given


@pytest.mark.parametrize(
    ("over", "problem"),
    [
        ({"branch": ""}, "branch must be a name"),
        ({"branch": 1}, "branch must be a name"),
        ({"core": "a"}, "core must be a list"),
        ({"core": [""]}, "core must be a list"),
        ({"core": [1]}, "core must be a list"),
        ({"timeout_s": 0}, "timeout_s must be above zero"),
        ({"timeout_s": True}, "timeout_s must be above zero"),
        ({"timeout_s": float("inf")}, "timeout_s must be above zero"),
        ({"gate": None}, "gate.type must be"),
        ({"gate": {"type": "other"}}, "gate.type must be"),
        ({"gate": {**COMMAND, "command": " "}}, "gate.command must be a command"),
        ({"gate": {**COMMAND, "command": 1}}, "gate.command must be a command"),
        ({"gate": {**COMMAND, "count_pattern": "passed"}}, "gate.count_pattern must be"),
        ({"gate": {**COMMAND, "count_pattern": "("}}, "gate.count_pattern must be"),
        ({"gate": {**COMMAND, "count_pattern": 1}}, "gate.count_pattern must be"),
        ({"gate": {"type": "command", "command": "true"}}, "gate.count_pattern must be"),
        ({"gate": {**GITHUB, "repo": "../x/y"}}, "gate.repo must be"),
        ({"gate": {**GITHUB, "repo": 1}}, "gate.repo must be"),
        ({"gate": {**GITHUB, "required": []}}, "gate.required must name"),
        ({"gate": {**GITHUB, "required": [""]}}, "gate.required must name"),
        ({"presubmit": ""}, "presubmit must be a command"),
        ({"presubmit": ["x"]}, "presubmit must be a command"),
        ({"setup": " "}, "setup must be a command"),
        ({"setup": None}, "setup must be a command"),
        ({"auto_land": 1}, "auto_land must be true or false"),
    ],
)
def test_a_wrong_key_is_named(over: dict[str, Any], problem: str) -> None:
    with pytest.raises(UsageError, match=problem):
        parse_config(json.dumps({"branch": "main", "gate": COMMAND, **over}))


@pytest.mark.parametrize("text", ["{", "[]"])
def test_a_config_that_is_no_object_is_refused(text: str) -> None:
    with pytest.raises(UsageError, match=r"invalid \.vexjoy-queue\.json"):
        parse_config(text)
