#!/usr/bin/env python3
"""Validate runtime entry files, slash-command frontmatter, and plugin manifests.

Stdlib only. Reads repo files; runs nothing.

Checks:
  1. Entry parity. AGENTS.md exists and is non-empty (Claude Code 2.1.277+, Codex,
     and Antigravity read it natively). CLAUDE.md must not exist (owner, 2026-12-07:
     "we only use AGENTS.md not CLAUDE.md"; a CLAUDE.md makes Claude Code skip
     AGENTS.md). GEMINI.md, when present, imports `@AGENTS.md` and every `@path`
     import in it resolves, so every runtime loads one rule set.
  2. Commands. Every commands/*.md opens with a `---` frontmatter block holding a
     non-empty `description:`.
  3. Plugins. Every plugins/<dir>/.claude-plugin/plugin.json is a JSON object whose
     `name` equals <dir> and that carries a `version`. A sibling marketplace.json lists
     the plugin with the same version, and its `source` resolves to a directory. Each
     `modules` entry in hooks/hooks.json resolves to a file.

Usage:
    python3 scripts/validate-entrypoints.py
    python3 scripts/validate-entrypoints.py --json
    python3 scripts/validate-entrypoints.py --root PATH

Exit codes: 0 all checks pass; 1 one or more failures.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
IMPORT_LINE = re.compile(r"^@(\S+)\s*$")
DESCRIPTION = re.compile(r"^description:\s*(.*)$")


def _import_targets(text: str) -> list[tuple[int, str]]:
    """(line, path) for each `@path` import line outside fenced code."""
    found: list[tuple[int, str]] = []
    in_fence = False
    for lineno, line in enumerate(text.splitlines(), 1):
        if line.lstrip().startswith(("```", "~~~")):
            in_fence = not in_fence
            continue
        m = None if in_fence else IMPORT_LINE.match(line)
        if m:
            found.append((lineno, m.group(1)))
    return found


def exists_exact(base: Path, rel: str, *, want_dir: bool = False) -> bool:
    """True when base/rel exists with exactly this case, so macOS and Windows agree with Linux."""
    current = base
    for part in rel.replace("\\", "/").split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            current = current.parent
            continue
        if not current.is_dir() or part not in {p.name for p in current.iterdir()}:
            return False
        current = current / part
    return current.is_dir() if want_dir else current.is_file()


def check_entrypoints(root: Path) -> list[str]:
    """Entry-file parity across Claude Code, Codex, Gemini CLI, and Antigravity."""
    failures: list[str] = []
    agents = root / "AGENTS.md"
    if not exists_exact(root, "AGENTS.md") or not agents.read_text(encoding="utf-8").strip():
        failures.append("AGENTS.md: missing or empty (the shared rule set every runtime loads)")
    if exists_exact(root, "CLAUDE.md"):
        failures.append(
            "CLAUDE.md: present; instructions live only in AGENTS.md (owner rule), "
            "and a CLAUDE.md makes Claude Code skip AGENTS.md: merge it into AGENTS.md and delete it"
        )
    importers = [("GEMINI.md", False)]
    for name, required in importers:
        path = root / name
        if not exists_exact(root, name):
            if required:
                failures.append(f"{name}: missing (Claude Code entry file)")
            continue
        imports = _import_targets(path.read_text(encoding="utf-8"))
        if "AGENTS.md" not in {target for _, target in imports}:
            failures.append(f"{name}: no `@AGENTS.md` import line; the runtime would not load AGENTS.md")
        for lineno, target in imports:
            if target.startswith("~") or not exists_exact(root, target.lstrip("/")):
                failures.append(f"{name}:{lineno}: import `@{target}` does not resolve to a repo file")
    return failures


def check_commands(root: Path) -> list[str]:
    """Every commands/*.md has frontmatter with a non-empty description."""
    failures: list[str] = []
    commands = root / "commands"
    if not commands.is_dir():
        return failures
    for md in sorted(commands.glob("*.md")):
        rel = md.relative_to(root).as_posix()
        lines = md.read_text(encoding="utf-8").splitlines()
        if not lines or lines[0].strip() != "---":
            failures.append(f"{rel}: no frontmatter (first line must be ---)")
            continue
        try:
            end = next(i for i in range(1, len(lines)) if lines[i].strip() == "---")
        except StopIteration:
            failures.append(f"{rel}: frontmatter never closes (no second ---)")
            continue
        values = [m.group(1).strip().strip("\"'") for line in lines[1:end] if (m := DESCRIPTION.match(line))]
        if not values or not values[0]:
            failures.append(f"{rel}: frontmatter has no non-empty description")
    return failures


def _load_json(path: Path, root: Path, failures: list[str]) -> object | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        failures.append(f"{path.relative_to(root).as_posix()}: invalid JSON ({exc})")
        return None


def check_plugins(root: Path) -> list[str]:
    """Plugin manifest, marketplace entry, and hook module parity."""
    failures: list[str] = []
    plugins = root / "plugins"
    if not plugins.is_dir():
        return failures
    for manifest in sorted(plugins.glob("*/.claude-plugin/plugin.json")):
        plugin_dir = manifest.parent.parent
        rel = manifest.relative_to(root).as_posix()
        data = _load_json(manifest, root, failures)
        if not isinstance(data, dict):
            if data is not None:
                failures.append(f"{rel}: must be a JSON object")
            continue
        name, version = data.get("name"), data.get("version")
        if name != plugin_dir.name:
            failures.append(f"{rel}: name {name!r} does not match directory {plugin_dir.name!r}")
        if not isinstance(version, str) or not version:
            failures.append(f"{rel}: missing version")

        market = manifest.parent / "marketplace.json"
        if market.is_file():
            mrel = market.relative_to(root).as_posix()
            mdata = _load_json(market, root, failures)
            entries = mdata.get("plugins") if isinstance(mdata, dict) else None
            matches = [e for e in entries or [] if isinstance(e, dict) and e.get("name") == name]
            if not matches:
                failures.append(f"{mrel}: lists no plugin named {name!r}")
            for entry in matches:
                if entry.get("version") != version:
                    failures.append(f"{mrel}: version {entry.get('version')!r} != plugin.json version {version!r}")
                source = entry.get("source")
                if isinstance(source, str) and not exists_exact(plugin_dir, source, want_dir=True):
                    failures.append(f"{mrel}: source {source!r} is not a directory under {plugin_dir.name}/")

        hooks_json = plugin_dir / "hooks" / "hooks.json"
        if hooks_json.is_file():
            hrel = hooks_json.relative_to(root).as_posix()
            hdata = _load_json(hooks_json, root, failures)
            modules = hdata.get("modules", []) if isinstance(hdata, dict) else []
            for module in modules if isinstance(modules, list) else []:
                if not isinstance(module, str) or not exists_exact(hooks_json.parent, module):
                    failures.append(f"{hrel}: module {module!r} does not resolve to a file")
    return failures


def run_all(root: Path) -> dict[str, list[str]]:
    return {
        "entrypoints": check_entrypoints(root),
        "commands": check_commands(root),
        "plugins": check_plugins(root),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--json", action="store_true", help="emit JSON output")
    parser.add_argument("--root", type=Path, default=REPO_ROOT, help="repo root (default: this checkout)")
    args = parser.parse_args()

    results = run_all(args.root)
    failed = any(results.values())
    if args.json:
        print(json.dumps({"failures": results, "exit_code": int(failed)}, indent=2))
    else:
        for section, failures in results.items():
            for line in failures:
                print(f"  {section.upper()}: {line}")
        total = sum(len(v) for v in results.values())
        print(f"\n{total} entry-point issue(s)" if failed else "Entry files, commands, and plugin manifests agree.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
