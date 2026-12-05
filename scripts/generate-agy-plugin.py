#!/usr/bin/env python3
"""Generate a native Antigravity (agy) plugin bundle for vexjoy-agent.

Produces a deterministic plugin directory at `<dest>/vexjoy-agent/` containing:
  - `plugin.json`: plugin metadata (name, repository, description)
  - `hooks.json`: Antigravity hooks config generated from `scripts/agy-hooks-allowlist.txt`
  - `rules/AGENTS.md`: copy of root `AGENTS.md`
  - `skills/`: copy or symlink of public skill directories (excluding support dirs)
  - `sidecars/auto-dream/sidecar.json`: schedule template for overnight memory consolidation

Usage:
    python3 scripts/generate-agy-plugin.py --dest ~/.gemini/config/plugins --mode copy
    python3 scripts/generate-agy-plugin.py --dest /tmp/plugins --dry-run
    python3 scripts/generate-agy-plugin.py --dest ~/.gemini/config/plugins --check
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import shutil
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.lib.atomic_io import atomic_write_text

PLUGIN_NAME = "vexjoy-agent"
PLUGIN_REPO = "https://github.com/thecodingshrimp/vexjoy-agent"
PLUGIN_DESCRIPTION = "VexJoy Agent: skills, rules, hooks, and sidecar templates for Antigravity CLI."

EXCLUDED_SKILL_DIRS = frozenset(
    {
        "shared-patterns",
        "kb",
        "voice-shared",
        "__pycache__",
        ".pytest_cache",
    }
)


def _load_hooks_generator() -> Any:
    """Load scripts/generate-agy-hooks-json.py as a module."""
    hooks_script = REPO_ROOT / "scripts" / "generate-agy-hooks-json.py"
    spec = importlib.util.spec_from_file_location("generate_agy_hooks_json", hooks_script)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Could not load {hooks_script}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def build_plugin_json() -> dict[str, Any]:
    """Return deterministic plugin.json payload."""
    return {
        "name": PLUGIN_NAME,
        "repository": PLUGIN_REPO,
        "description": PLUGIN_DESCRIPTION,
    }


def build_sidecar_json() -> dict[str, Any]:
    """Return deterministic auto-dream sidecar.json schedule template."""
    return {
        "name": "auto-dream",
        "description": "Overnight memory consolidation via scheduled agentapi conversation.",
        "builtin": "schedule",
        "schedule": "0 3 * * *",
        "enabled": False,
        "action": {
            "type": "command",
            "command": "agentapi new-conversation --prompt '/auto-dream'",
        },
    }


def build_hooks_json(repo_root: Path = REPO_ROOT) -> dict[str, Any]:
    """Generate hooks.json dict from scripts/agy-hooks-allowlist.txt."""
    mod = _load_hooks_generator()
    allowlist_path = repo_root / "scripts" / "agy-hooks-allowlist.txt"
    entries = mod.parse_allowlist(allowlist_path.read_text(encoding="utf-8"))
    hooks_dir = repo_root / "hooks"
    return (
        mod.build_hooks_payload(entries, hooks_dir)
        if hasattr(mod, "build_hooks_payload")
        else _fallback_hooks_payload(entries, hooks_dir)
    )


def _fallback_hooks_payload(entries: list[dict[str, Any]], hooks_dir: Path) -> dict[str, Any]:
    """Build AGY hooks.json payload when build_hooks_payload is not exported."""
    group: dict[str, Any] = {"enabled": True}
    for entry in entries:
        event = entry["event"]
        handler: dict[str, Any] = {
            "type": "command",
            "command": f"python3 {hooks_dir / entry['filename']}",
            "timeout": 15,
        }
        if event in {"PreToolUse", "PostToolUse"}:
            matcher = entry.get("metadata", {}).get("matcher", "*")
            group.setdefault(event, []).append({"matcher": matcher, "hooks": [handler]})
        else:
            group.setdefault(event, []).append(handler)
    return {PLUGIN_NAME: group}


def discover_public_skills(skills_root: Path) -> list[tuple[str, Path]]:
    """Return sorted list of (relative_name, path) for public skill directories."""
    if not skills_root.is_dir():
        return []
    found: list[tuple[str, Path]] = []
    for child in sorted(skills_root.iterdir()):
        if not child.is_dir() or child.name in EXCLUDED_SKILL_DIRS or child.name.startswith("."):
            continue
        if (child / "SKILL.md").is_file():
            found.append((child.name, child))
            continue
        # Category directory (e.g., skills/meta/do)
        for sub in sorted(child.iterdir()):
            if not sub.is_dir() or sub.name in EXCLUDED_SKILL_DIRS or sub.name.startswith("."):
                continue
            if (sub / "SKILL.md").is_file():
                found.append((f"{child.name}/{sub.name}", sub))
    return found


def generate_plugin(
    dest: Path,
    mode: str = "copy",
    dry_run: bool = False,
    check: bool = False,
    repo_root: Path = REPO_ROOT,
) -> tuple[bool, list[str]]:
    """Generate or check the AGY plugin bundle at `<dest>/vexjoy-agent/`.

    Returns (ok, messages). When `check=True`, returns ok=False if any required
    file is missing or out of date.
    """
    plugin_dir = dest / PLUGIN_NAME
    messages: list[str] = []
    mismatches: list[str] = []

    expected_json_files: dict[Path, str] = {
        plugin_dir / "plugin.json": json.dumps(build_plugin_json(), indent=2) + "\n",
        plugin_dir / "hooks.json": json.dumps(build_hooks_json(repo_root), indent=2) + "\n",
        plugin_dir / "sidecars" / "auto-dream" / "sidecar.json": json.dumps(build_sidecar_json(), indent=2) + "\n",
    }

    agents_src = repo_root / "AGENTS.md"
    agents_dst = plugin_dir / "rules" / "AGENTS.md"
    agents_text = agents_src.read_text(encoding="utf-8") if agents_src.is_file() else ""

    skills = discover_public_skills(repo_root / "skills")

    if check:
        for path, expected in expected_json_files.items():
            if not path.is_file():
                mismatches.append(f"MISSING: {path}")
            elif path.read_text(encoding="utf-8") != expected:
                mismatches.append(f"STALE: {path}")
        if not agents_dst.is_file():
            mismatches.append(f"MISSING: {agents_dst}")
        elif agents_dst.read_text(encoding="utf-8") != agents_text:
            mismatches.append(f"STALE: {agents_dst}")
        skills_dir = plugin_dir / "skills"
        if not skills_dir.is_dir():
            mismatches.append(f"MISSING: {skills_dir}")
        else:
            for rel, _ in skills:
                target = skills_dir / rel
                if not target.exists():
                    mismatches.append(f"MISSING skill: {target}")
        if mismatches:
            return False, mismatches
        return True, [f"OK: {plugin_dir} is up to date ({len(skills)} skills)."]

    if dry_run:
        messages.append(
            f"[dry-run] Would write {len(expected_json_files)} JSON files + rules/AGENTS.md to {plugin_dir}"
        )
        messages.append(f"[dry-run] Would {mode} {len(skills)} skills into {plugin_dir / 'skills'}")
        return True, messages

    for path, content in expected_json_files.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_text(path, content)
        messages.append(f"Wrote {path}")

    agents_dst.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(agents_dst, agents_text)
    messages.append(f"Wrote {agents_dst}")

    skills_dst_root = plugin_dir / "skills"
    skills_dst_root.mkdir(parents=True, exist_ok=True)
    for rel, src_path in skills:
        dst_path = skills_dst_root / rel
        dst_path.parent.mkdir(parents=True, exist_ok=True)
        if dst_path.is_symlink() or dst_path.is_file():
            dst_path.unlink()
        elif dst_path.is_dir():
            shutil.rmtree(dst_path)

        if mode == "symlink":
            os.symlink(src_path, dst_path)
        else:
            shutil.copytree(src_path, dst_path)
    messages.append(f"Installed {len(skills)} skills ({mode}) into {skills_dst_root}")
    return True, messages


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate native Antigravity plugin bundle for vexjoy-agent.")
    parser.add_argument(
        "--dest",
        type=Path,
        default=Path.home() / ".gemini" / "config" / "plugins",
        help="Destination plugins directory (bundle created at <dest>/vexjoy-agent/).",
    )
    parser.add_argument(
        "--mode",
        choices=("copy", "symlink"),
        default="copy",
        help="How to install skills into the plugin bundle.",
    )
    parser.add_argument("--dry-run", action="store_true", help="Preview actions without writing files.")
    parser.add_argument("--check", action="store_true", help="Verify existing bundle is up to date.")
    args = parser.parse_args(argv)

    ok, messages = generate_plugin(
        dest=args.dest,
        mode=args.mode,
        dry_run=args.dry_run,
        check=args.check,
    )
    for msg in messages:
        print(msg)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
