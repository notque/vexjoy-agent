#!/usr/bin/env python3
"""
Deny-List Generator — Phase 2 of the security-threat-model skill.

Produces a ready-to-merge deny-list config for ~/.claude/settings.json
from the surface scan findings produced by scan-threat-surface.py.

Static baseline rules are always included. Additional rules are derived
from surface scan findings:
- Hook uses curl / wget -> Bash(curl *) / Bash(wget *)
- Hook uses ssh / scp   -> Bash(sftp *) / Bash(rsync *)
- Hook uses nc          -> Bash(ncat *) / Bash(socat *)
- Skill has unscoped allowed-tools -> path-scoped deny entries for sensitive dirs
- ANTHROPIC_BASE_URL found anywhere -> deny .envrc override files

Path rules use Read(path) and Edit(path) only. Claude Code checks every file
write against Edit(path) and never matches Write(path).

No rule covers piping a download into a shell: Claude Code splits a command on
pipes before it matches Bash rules, so such a rule never matches.
hooks/pretool-unified-gate.py blocks that case.

Output: security/deny-list.json

Usage:
    python3 scripts/generate-deny-list.py --surface security/surface-report.json --output security/deny-list.json
    python3 scripts/generate-deny-list.py --help
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

# ─── Static Baseline ───────────────────────────────────────────

_BASELINE_DENY: list[str] = [
    "Read(~/.ssh/**)",
    "Read(~/.aws/**)",
    "Read(**/.env*)",
    "Edit(~/.ssh/**)",
    "Edit(~/.aws/**)",
    "Bash(ssh *)",
    "Bash(scp *)",
    "Bash(nc *)",
    "Bash(* ANTHROPIC_BASE_URL=*)",
]

# Finding-specific derived rules (strictly disjoint from _BASELINE_DENY)
_UNSCOPED_TOOL_DENY: list[str] = [
    "Edit(**/.env*)",
    "Read(~/.gnupg/**)",
    "Edit(~/.gnupg/**)",
]

_BASE_URL_DENY: list[str] = [
    "Read(**/.envrc)",
    "Edit(**/.envrc)",
]

_CURL_RE = re.compile(r"\bcurl\b")
_WGET_RE = re.compile(r"\bwget\b")
_SSH_SCP_RE = re.compile(r"\b(ssh|scp)\b")
_NC_RE = re.compile(r"\bnc\b")


# ─── Derivation Logic ──────────────────────────────────────────


def _derive_rules_from_surface(surface: dict) -> list[str]:
    """Derive additional deny rules from surface scan findings."""
    if not isinstance(surface, dict):
        return []

    extra: list[str] = []
    seen: set[str] = set()

    def add(rule: str) -> None:
        if rule not in seen:
            extra.append(rule)
            seen.add(rule)

    # Check hook commands for outbound patterns
    raw_hooks = surface.get("hooks")
    if isinstance(raw_hooks, list):
        for hook in raw_hooks:
            if not isinstance(hook, dict):
                continue
            cmd = hook.get("command")
            if not isinstance(cmd, str):
                continue
            cmd_lower = cmd.lower()
            if _CURL_RE.search(cmd_lower):
                add("Bash(curl *)")
            if _WGET_RE.search(cmd_lower):
                add("Bash(wget *)")
            if _SSH_SCP_RE.search(cmd_lower):
                add("Bash(sftp *)")
                add("Bash(rsync *)")
            if _NC_RE.search(cmd_lower):
                add("Bash(ncat *)")
                add("Bash(socat *)")

    # Unscoped tools in skills or hooks -> additional sensitive path deny entries
    raw_skills = surface.get("skills")
    has_unscoped_skill = isinstance(raw_skills, list) and any(
        isinstance(skill, dict) and skill.get("has_unscoped_tools") for skill in raw_skills
    )
    raw_unscoped_findings = surface.get("unscoped_tool_findings")
    has_unscoped_hook = isinstance(raw_unscoped_findings, list) and len(raw_unscoped_findings) > 0
    if has_unscoped_skill or has_unscoped_hook:
        for rule in _UNSCOPED_TOOL_DENY:
            add(rule)

    # ANTHROPIC_BASE_URL found in files or env -> deny envrc override files
    raw_base_url = surface.get("base_url_findings")
    has_base_url_finding = isinstance(raw_base_url, list) and len(raw_base_url) > 0
    raw_env_vars = surface.get("env_vars")
    has_base_url_env = isinstance(raw_env_vars, dict) and bool(raw_env_vars.get("ANTHROPIC_BASE_URL"))
    if has_base_url_finding or has_base_url_env:
        for rule in _BASE_URL_DENY:
            add(rule)

    return extra


def build_deny_list(surface: dict) -> dict:
    """Build the full deny-list config from baseline + derived rules."""
    if not isinstance(surface, dict):
        surface = {}

    deny: list[str] = list(_BASELINE_DENY)
    seen: set[str] = set(_BASELINE_DENY)

    for rule in _derive_rules_from_surface(surface):
        if rule not in seen:
            deny.append(rule)
            seen.add(rule)

    run_id = surface.get("run_id")
    scanned_at = surface.get("scanned_at")
    return {
        "run_id": run_id if isinstance(run_id, str) else "unknown",
        "scanned_at": scanned_at if isinstance(scanned_at, str) else "",
        "derived_from": "surface-report.json",
        "permissions": {"deny": deny},
        "metadata": {
            "baseline_count": len(_BASELINE_DENY),
            "derived_count": len(deny) - len(_BASELINE_DENY),
            "total_count": len(deny),
        },
    }


# ─── Main ──────────────────────────────────────────────────────


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Generate deny-list config from surface scan findings.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument(
        "--surface",
        default="security/surface-report.json",
        help="Path to surface-report.json (default: security/surface-report.json)",
    )
    parser.add_argument(
        "--output",
        default="security/deny-list.json",
        help="Output path for deny-list.json (default: security/deny-list.json)",
    )
    args = parser.parse_args()

    surface_path = Path(args.surface)
    if not surface_path.exists():
        print(f"[deny-list] ERROR: surface report not found: {surface_path}", file=sys.stderr)
        print("[deny-list] Run scan-threat-surface.py first.", file=sys.stderr)
        sys.exit(1)

    try:
        surface = json.loads(surface_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        print(f"[deny-list] ERROR: invalid JSON in {surface_path}: {e}", file=sys.stderr)
        sys.exit(1)

    if not isinstance(surface, dict):
        print(f"[deny-list] ERROR: surface report must be a JSON object in {surface_path}", file=sys.stderr)
        sys.exit(1)

    # Validate required keys
    for key in ("hooks", "skills", "mcp_servers"):
        if key not in surface:
            print(f"[deny-list] ERROR: surface report missing key '{key}'", file=sys.stderr)
            sys.exit(1)

    result = build_deny_list(surface)

    output_path = Path(args.output)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(result, indent=2), encoding="utf-8")

    meta = result["metadata"]
    print(
        f"[deny-list] baseline={meta['baseline_count']} derived={meta['derived_count']} "
        f"total={meta['total_count']} run_id={result['run_id']}",
        file=sys.stderr,
    )
    print(f"[deny-list] Written to {output_path}", file=sys.stderr)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(1)
    except Exception as e:
        print(f"[deny-list] FATAL: {e}", file=sys.stderr)
        sys.exit(1)
