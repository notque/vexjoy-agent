"""The merge queue's config, `.vexjoy-queue.json`: read by merge-queue.py and graph-loop.py, on every platform."""

from __future__ import annotations

import json
import math
import re
from typing import Any

CONFIG_NAME = ".vexjoy-queue.json"
DEFAULT_TIMEOUT_S = 3600


class UsageError(Exception):
    """Wrong use, a refused ref, or a bad config: exit 2."""


def parse_config(text: str) -> dict[str, Any]:
    """Validate the config. Anything that could let an ungated commit through is an error."""

    def need(ok: bool, what: str) -> None:
        if not ok:
            raise UsageError(f"invalid {CONFIG_NAME}: {what}")

    def is_names(value: Any) -> bool:
        return isinstance(value, list) and all(isinstance(v, str) and v for v in value)

    try:
        cfg = json.loads(text)
    except ValueError as exc:
        raise UsageError(f"invalid {CONFIG_NAME}: {exc}")
    need(isinstance(cfg, dict), "not an object")
    cfg = {"core": [], "timeout_s": DEFAULT_TIMEOUT_S, "auto_land": False, **cfg}
    need(isinstance(cfg.get("branch"), str) and bool(cfg["branch"]), "branch must be a name")
    need(is_names(cfg["core"]), "core must be a list of globs")
    limit = cfg["timeout_s"]
    need(type(limit) in (int, float) and math.isfinite(limit) and limit > 0, "timeout_s must be above zero")
    gate: Any = cfg.get("gate")
    need(isinstance(gate, dict) and gate.get("type") in ("command", "github"), "gate.type must be command or github")
    if gate["type"] == "command":
        need(isinstance(gate.get("command"), str) and bool(gate["command"].strip()), "gate.command must be a command")
        try:
            groups = re.compile(gate["count_pattern"]).groups
        except (KeyError, TypeError, re.error):
            groups = 0
        need(groups > 0, "gate.count_pattern must be a pattern with a group for the count")
    else:
        repo = gate.get("repo")
        need(isinstance(repo, str) and bool(re.fullmatch(r"[\w.-]+/[\w.-]+", repo)), "gate.repo must be ACCOUNT/NAME")
        need(is_names(gate.get("required")) and bool(gate["required"]), "gate.required must name at least one check")
    for key in ("presubmit", "setup"):
        value = cfg.get(key, "none given")
        need(isinstance(value, str) and bool(value.strip()), f"{key} must be a command")
    need(isinstance(cfg["auto_land"], bool), "auto_land must be true or false")
    return cfg
