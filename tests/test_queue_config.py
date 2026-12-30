"""The merge queue waits for checks that CI really runs on its branches."""

from __future__ import annotations

import json
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[1]


def test_every_required_check_is_a_job_that_runs_on_a_queue_branch() -> None:
    config = json.loads((REPO / ".vexjoy-queue.json").read_text(encoding="utf-8"))
    flow = yaml.safe_load((REPO / ".github/workflows/test.yml").read_text(encoding="utf-8"))
    assert flow[True]["push"]["branches"] == ["queue/**"]
    required = set(config["gate"]["required"])
    assert {"linux", "macos", "windows", "lint", "planted-bugs", "bench-abba"} <= required
    assert required <= set(flow["jobs"]), "a check that never appears would time out every landing"
    for name in required:
        assert "pull_request'" not in str(flow["jobs"][name].get("if", "")), f"{name} skips some events"
