#!/usr/bin/env python3
"""
mcp-registry.py -- Single source of truth for MCP server metadata.

Used by /install, /do router, and install-doctor.py to discover,
configure, and validate MCP servers in the VexJoy Agent.

Usage:
    python3 scripts/mcp-registry.py list              # Table of all MCPs
    python3 scripts/mcp-registry.py list --json        # JSON array
    python3 scripts/mcp-registry.py get chrome-devtools        # Details for one MCP
    python3 scripts/mcp-registry.py get chrome-devtools --json # JSON for one MCP
    python3 scripts/mcp-registry.py check              # Check which MCPs are configured

Exit codes:
    0 -- Success
    1 -- MCP not found (get) or no MCPs configured (check)
    2 -- Usage error
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

REGISTRY: dict[str, dict[str, Any]] = {
    "chrome-devtools": {
        "name": "Chrome DevTools MCP",
        "description": "Live browser debugging, performance profiling, network inspection",
        "install_command": "claude mcp add chrome-devtools -- npx chrome-devtools-mcp@latest",
        "docs_url": "https://developer.chrome.com/blog/chrome-devtools-mcp",
        "tool_prefix": "mcp__chrome-devtools__",
        "paired_skills": ["wordpress-live-validation"],
        "use_cases": [
            "inspect page",
            "lighthouse",
            "console errors",
            "network requests",
            "performance profile",
            "debug in browser",
            "check my site",
        ],
        "category": "browser",
        "requires": "Chrome browser with DevTools MCP enabled",
    },
    "playwright": {
        "name": "Playwright MCP",
        "description": "Automated browser testing, validation workflows, screenshot comparison",
        "install_command": "claude mcp add playwright -- npx @anthropic-ai/mcp-playwright@latest",
        "docs_url": "https://github.com/anthropics/mcp-playwright",
        "tool_prefix": "mcp__plugin_playwright_playwright__",
        "paired_skills": ["wordpress-live-validation"],
        "use_cases": [
            "validate page",
            "test layout",
            "automated check",
            "screenshot test",
            "responsive check",
            "browser test",
        ],
        "category": "browser",
        "requires": "Node.js 20+",
    },
    "gopls": {
        "name": "gopls MCP",
        "description": "Go workspace intelligence: symbols, diagnostics, references, vulncheck",
        "install_command": "claude mcp add gopls -- gopls mcp",
        "docs_url": "https://pkg.go.dev/golang.org/x/tools/gopls",
        "tool_prefix": "mcp__gopls__",
        "paired_skills": ["go-patterns"],
        "use_cases": ["Go workspace", ".go files", "go.mod", "Go symbols", "Go diagnostics"],
        "category": "language",
        "requires": "gopls installed (go install golang.org/x/tools/gopls@latest)",
    },
    "context7": {
        "name": "Context7 MCP",
        "description": "Library documentation lookups and API reference",
        "install_command": "claude mcp add context7 -- npx @anthropic-ai/mcp-context7@latest",
        "docs_url": "https://context7.com",
        "tool_prefix": "mcp__plugin_context7_context7__",
        "paired_skills": [],
        "use_cases": ["library docs", "API reference", "how do I use X", "unfamiliar library"],
        "category": "documentation",
        "requires": "Node.js 20+",
    },
}

# Settings files where MCP servers may be configured
SETTINGS_PATHS = [
    Path.home() / ".claude" / "settings.json",
    Path.home() / ".claude" / "settings.local.json",
    Path.home() / ".claude.json",
]


def _agy_mcp_config_paths(home: Path | None = None) -> list[Path]:
    """Return Antigravity mcp_config.json paths (global and per-plugin)."""
    base = home or Path.home()
    paths = [base / ".gemini" / "config" / "mcp_config.json"]
    plugins_dir = base / ".gemini" / "config" / "plugins"
    if plugins_dir.is_dir():
        paths.extend(sorted(plugins_dir.glob("*/mcp_config.json")))
    return paths


def validate_agy_mcp_config(path: Path) -> tuple[set[str], list[str]]:
    """Validate an Antigravity mcp_config.json file.

    Supports Stdio (`command`, optional `args`/`env`) and Streamable HTTP (`url`).
    Flags legacy `/sse` endpoints with a warning.
    Returns (server_names, warnings).
    """
    servers: set[str] = set()
    warnings: list[str] = []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as exc:
        return servers, [f"{path}: failed to read/parse ({exc})"]

    mcp_servers = data.get("mcpServers", {})
    if not isinstance(mcp_servers, dict):
        return servers, [f"{path}: 'mcpServers' must be an object"]

    for name, cfg in mcp_servers.items():
        if not isinstance(cfg, dict):
            warnings.append(f"{path}: server {name!r} entry must be an object")
            continue
        has_stdio = isinstance(cfg.get("command"), str) and bool(cfg["command"].strip())
        url = cfg.get("url")
        has_http = isinstance(url, str) and bool(url.strip())
        if not has_stdio and not has_http:
            warnings.append(f"{path}: server {name!r} missing 'command' (Stdio) or 'url' (Streamable HTTP)")
            continue
        servers.add(name)
        if has_http and url.rstrip("/").endswith("/sse"):
            warnings.append(f"{path}: server {name!r} uses legacy /sse endpoint ({url}); migrate to Streamable HTTP")
    return servers, warnings


def _load_configured_servers(home: Path | None = None) -> set[str]:
    """Parse all known settings and AGY mcp_config.json files and return configured mcpServers keys."""
    configured: set[str] = set()
    for path in SETTINGS_PATHS:
        try:
            data = json.loads(path.read_text())
            for key in data.get("mcpServers", {}):
                configured.add(key)
        except (json.JSONDecodeError, OSError):
            continue
    for path in _agy_mcp_config_paths(home):
        if path.is_file():
            servers, _ = validate_agy_mcp_config(path)
            configured.update(servers)
    return configured


# ---------------------------------------------------------------------------
# Subcommands
# ---------------------------------------------------------------------------


def cmd_list(*, use_json: bool) -> int:
    """List all registered MCP servers."""
    if use_json:
        print(json.dumps([{**v, "key": k} for k, v in REGISTRY.items()], indent=2))
        return 0

    # Table header
    print()
    print(f"  {'Name':<24} {'Category':<16} {'Description'}")
    print(f"  {'----':<24} {'--------':<16} {'-----------'}")
    for key, entry in REGISTRY.items():
        print(f"  {key:<24} {entry['category']:<16} {entry['description']}")
    print()
    return 0


def cmd_get(name: str, *, use_json: bool) -> int:
    """Get details for a single MCP server."""
    entry = REGISTRY.get(name)
    if entry is None:
        print(f"Unknown MCP server: {name}", file=sys.stderr)
        print(f"Available: {', '.join(REGISTRY)}", file=sys.stderr)
        return 1

    if use_json:
        print(json.dumps(entry, indent=2))
        return 0

    print()
    print(f"  {entry['name']}")
    print(f"  {'-' * len(entry['name'])}")
    print(f"  Description:  {entry['description']}")
    print(f"  Category:     {entry['category']}")
    print(f"  Requires:     {entry['requires']}")
    print(f"  Docs:         {entry['docs_url']}")
    print(f"  Tool prefix:  {entry['tool_prefix']}")
    print(f"  Install:      {entry['install_command']}")
    if entry["paired_skills"]:
        print(f"  Skills:       {', '.join(entry['paired_skills'])}")
    print(f"  Use cases:    {', '.join(entry['use_cases'])}")
    print()
    return 0


def cmd_check(*, use_json: bool) -> int:
    """Check which MCP servers appear configured in settings files."""
    configured_servers = _load_configured_servers()
    results: list[dict[str, Any]] = []

    for key, entry in REGISTRY.items():
        configured = key in configured_servers
        results.append({**entry, "key": key, "configured": configured})

    if use_json:
        print(json.dumps(results, indent=2))
    else:
        print()
        print(f"  {'Name':<24} {'Category':<16} {'Configured'}")
        print(f"  {'----':<24} {'--------':<16} {'----------'}")
        for r in results:
            status = "yes" if r["configured"] else "no"
            print(f"  {r['key']:<24} {r['category']:<16} {status}")
        print()

        configured_count = sum(1 for r in results if r["configured"])
        print(f"  {configured_count}/{len(results)} MCP servers configured")
        for path in _agy_mcp_config_paths():
            if path.is_file():
                _, warnings = validate_agy_mcp_config(path)
                for w in warnings:
                    print(f"  WARNING: {w}")
        print()

    any_configured = any(r["configured"] for r in results)
    return 0 if any_configured else 1


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    """Build the argument parser."""
    parser = argparse.ArgumentParser(
        prog="mcp-registry.py",
        description="MCP server registry for the VexJoy Agent.",
    )
    sub = parser.add_subparsers(dest="command")

    list_p = sub.add_parser("list", help="List all registered MCP servers")
    list_p.add_argument("--json", action="store_true", help="Output as JSON")

    get_p = sub.add_parser("get", help="Get details for one MCP server")
    get_p.add_argument("name", help="MCP server key (e.g. chrome-devtools)")
    get_p.add_argument("--json", action="store_true", help="Output as JSON")

    check_p = sub.add_parser("check", help="Check which MCPs are configured")
    check_p.add_argument("--json", action="store_true", help="Output as JSON")

    return parser


def main() -> int:
    """Entry point."""
    parser = build_parser()
    args = parser.parse_args()

    if args.command is None:
        parser.print_help()
        return 2

    if args.command == "list":
        return cmd_list(use_json=args.json)
    elif args.command == "get":
        return cmd_get(args.name, use_json=args.json)
    elif args.command == "check":
        return cmd_check(use_json=args.json)

    parser.print_help()
    return 2


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
    except BrokenPipeError:
        sys.exit(0)
