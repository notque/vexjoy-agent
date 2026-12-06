#!/usr/bin/env python3
"""Validate VexJoy skills and Antigravity custom agents against Antigravity size and budget limits.

Checks official Antigravity bounds (https://antigravity.google/docs/skills):
  - Frontmatter `name` <= 64 chars
  - Frontmatter `description` required (warn if > 1,024 chars)
  - Preloaded body size <= 24,000 bytes (warn if > 20,000 bytes)
  - Line count <= 800 lines (warn if > 500 lines)
  - Aggregate customization budget estimate <= 20,000 tokens (warn if > 15,000)
  - Optional `--strict`: fail if `${CLAUDE_SKILL_DIR}` appears in `skills/meta/do/SKILL.md` or `skills/meta/d/SKILL.md`

Pure stdlib. Exit 0 when within budget, 1 on errors.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.lib.frontmatter import parse_frontmatter

MAX_NAME_CHARS = 64
WARN_DESC_CHARS = 1024
WARN_BODY_BYTES = 20000
MAX_BODY_BYTES = 24000
WARN_LINES = 500
MAX_LINES = 800
WARN_AGGREGATE_TOKENS = 15000
MAX_AGGREGATE_TOKENS = 20000


def _split_frontmatter_and_body(text: str) -> tuple[dict[str, Any], str]:
    fm, body = parse_frontmatter(text)
    return (fm or {}), body


def check_repo_budget(repo_root: Path = REPO_ROOT, *, strict: bool = False) -> dict[str, Any]:
    """Audit skills and Antigravity base agents under *repo_root* against Antigravity limits."""
    errors: list[str] = []
    warnings: list[str] = []

    skill_files = sorted(
        {
            *(repo_root / "skills").glob("*/*/SKILL.md"),
            *(repo_root / "skills").glob("*/SKILL.md"),
        }
    )
    agent_files = sorted((repo_root / "scripts" / "vexinstall" / "agy-agents").glob("*.md"))

    total_chars = 0
    for path in skill_files:
        rel = path.relative_to(repo_root).as_posix()
        text = path.read_text(encoding="utf-8", errors="replace")
        fm, body = _split_frontmatter_and_body(text)

        name = str(fm.get("name") or path.parent.name).strip()
        desc = " ".join(str(fm.get("description") or "").split())
        if len(name) > MAX_NAME_CHARS:
            errors.append(f"{rel}: frontmatter name exceeds {MAX_NAME_CHARS} chars ({len(name)})")
        if not desc:
            errors.append(f"{rel}: missing required frontmatter description")
        elif len(desc) > WARN_DESC_CHARS:
            warnings.append(f"{rel}: description exceeds {WARN_DESC_CHARS} chars ({len(desc)})")

        body_bytes = len(body.encode("utf-8"))
        if body_bytes > MAX_BODY_BYTES:
            msg = f"{rel}: body exceeds {MAX_BODY_BYTES} bytes ({body_bytes})"
            if strict:
                errors.append(msg)
            else:
                warnings.append(msg)
        elif body_bytes > WARN_BODY_BYTES:
            warnings.append(f"{rel}: body exceeds {WARN_BODY_BYTES} bytes ({body_bytes})")

        line_count = len(text.splitlines())
        if line_count > MAX_LINES:
            errors.append(f"{rel}: exceeds {MAX_LINES} lines ({line_count})")
        elif line_count > WARN_LINES:
            warnings.append(f"{rel}: exceeds {WARN_LINES} lines ({line_count})")

        if strict and rel in ("skills/meta/do/SKILL.md", "skills/meta/d/SKILL.md") and "${CLAUDE_SKILL_DIR}" in text:
            errors.append(f"{rel}: contains unexpanded ${{CLAUDE_SKILL_DIR}}")

        total_chars += len(name) + len(f"~/.gemini/config/skills/{name}/SKILL.md") + len(desc)

    for path in agent_files:
        rel = path.relative_to(repo_root).as_posix()
        text = path.read_text(encoding="utf-8", errors="replace")
        fm, _body = _split_frontmatter_and_body(text)
        name = str(fm.get("name") or path.stem).strip()
        desc = " ".join(str(fm.get("description") or "").split())
        if not desc:
            errors.append(f"{rel}: missing required frontmatter description")
        total_chars += len(name) + len(f"~/.gemini/config/agents/{path.name}") + len(desc)

    estimated_tokens = (total_chars + 3) // 4
    if estimated_tokens > MAX_AGGREGATE_TOKENS:
        errors.append(
            f"aggregate customization budget exceeds {MAX_AGGREGATE_TOKENS} tokens (~{estimated_tokens} tokens)"
        )
    elif estimated_tokens > WARN_AGGREGATE_TOKENS:
        warnings.append(
            f"aggregate customization budget exceeds {WARN_AGGREGATE_TOKENS} tokens (~{estimated_tokens} tokens)"
        )

    return {
        "skills_scanned": len(skill_files),
        "agents_scanned": len(agent_files),
        "estimated_tokens": estimated_tokens,
        "max_tokens": MAX_AGGREGATE_TOKENS,
        "errors": errors,
        "warnings": warnings,
        "ok": not errors,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-root", type=Path, default=REPO_ROOT, help="Repository root to scan.")
    parser.add_argument(
        "--strict", action="store_true", help="Also fail on ${CLAUDE_SKILL_DIR} in do/SKILL.md and d/SKILL.md."
    )
    parser.add_argument("--json", dest="json_output", action="store_true", help="Emit JSON summary.")
    args = parser.parse_args(argv)

    result = check_repo_budget(args.repo_root.resolve(), strict=args.strict)
    if args.json_output:
        sys.stdout.write(json.dumps(result, indent=2) + "\n")
    else:
        for w in result["warnings"]:
            print(f"WARN: {w}", file=sys.stderr)
        for e in result["errors"]:
            print(f"ERROR: {e}", file=sys.stderr)
        print(
            f"scanned={result['skills_scanned']} skills, {result['agents_scanned']} agy-agents; "
            f"estimated_tokens={result['estimated_tokens']}/{result['max_tokens']}; "
            f"errors={len(result['errors'])}"
        )
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
