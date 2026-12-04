#!/usr/bin/env python3
"""Validate that every relative/absolute repo-rooted link in docs/ + root markdown resolves.

Walks `docs/*.md` and the root guides (README.md, CONTRIBUTING.md, CLAUDE.md, AGENTS.md,
GEMINI.md, hooks/README.md, .local.example/README.md), extracts markdown links and
inline backtick paths that look like repo paths, and verifies each target exists on disk.

Exits 0 when every link resolves; exits 1 when any link is broken.

Skips:
- External links (http://, https://, mailto:)
- Anchor-only links (#section)
- File anchors are checked for file existence; the anchor itself is not verified.

`--scope toolkit` checks markdown links in skills/, agents/, commands/, hooks/ and
plugins/ instead. Each link resolves relative to its file against a case-exact set of
repo paths (tracked plus untracked-not-ignored in a git checkout), so a wrong-case link
fails on every OS. Links into adr/ fail: adr/ is gitignored and never in a clone.
Links inside fenced code blocks and inline code spans are not links and are skipped.

Usage:
    python3 scripts/validate-doc-links.py
    python3 scripts/validate-doc-links.py --json    # machine-readable output
    python3 scripts/validate-doc-links.py --scope toolkit
"""

from __future__ import annotations

import argparse
import json
import os
import posixpath
import re
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
DOCS_DIR = REPO_ROOT / "docs"
# Markdown links resolve relative to the file; backtick paths resolve from the repo root.
ROOT_MARKDOWN = [
    "README.md",
    "CONTRIBUTING.md",
    "CLAUDE.md",
    "AGENTS.md",
    "GEMINI.md",
    "hooks/README.md",
    ".local.example/README.md",
]

# Paths that legitimately appear in docs as references but don't exist on disk:
# - runtime-created directories (created by hooks at session time)
# - intentionally-documented deleted stubs (the doc says "Removed. X was deleted.")
ALLOWLIST = {
    "adr/completed",  # Created at runtime by adr-lifecycle-on-merge.py when an ADR is marked COMPLETE
    "hooks/auto-plan-detector.py",  # Deleted stub, documented as removed in injected-context-contracts.md
    ".claude/settings.local.json",  # Gitignored repo-local override file, documented as such
}

# Markdown link: [text](target)
MD_LINK = re.compile(r"\[(?:[^\]]*)\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
# Backtick code path that looks like a repo file: `path/to/file.ext` or `dir/`
BACKTICK_PATH = re.compile(
    r"`("
    r"(?:agents|skills|hooks|scripts|adr|docs|templates|\.claude|\.github)"
    r"/[^`\s]+"
    r")`"
)
EXTERNAL = re.compile(r"^(?:https?://|mailto:|tel:)")


def collect_markdown_files() -> list[Path]:
    files = []
    if DOCS_DIR.is_dir():
        files.extend(sorted(DOCS_DIR.rglob("*.md")))
    for name in ROOT_MARKDOWN:
        p = REPO_ROOT / name
        if p.is_file():
            files.append(p)
    return files


def strip_anchor(target: str) -> str:
    return target.split("#", 1)[0]


def resolve_target(source: Path, target: str, from_repo_root: bool = False) -> Path:
    if target.startswith("/") or from_repo_root:
        return REPO_ROOT / target.lstrip("/")
    return (source.parent / target).resolve()


def is_template(target: str) -> bool:
    """Skip glob patterns and {placeholder} or <placeholder> templates — they aren't real paths."""
    return "*" in target or "{" in target or "<" in target or "..." in target


def check_link(source: Path, raw_target: str, from_repo_root: bool = False) -> tuple[bool, str]:
    if EXTERNAL.match(raw_target):
        return True, "external"
    bare = strip_anchor(raw_target).strip()
    if not bare:
        return True, "anchor-only"
    if is_template(bare):
        return True, "template"
    if bare.rstrip("/") in ALLOWLIST:
        return True, "allowlisted"
    resolved = resolve_target(source, bare, from_repo_root=from_repo_root)
    if resolved.exists():
        return True, "ok"
    return False, str(resolved.relative_to(REPO_ROOT) if resolved.is_relative_to(REPO_ROOT) else resolved)


# ---------------------------------------------------------------------------
# --scope toolkit
# ---------------------------------------------------------------------------

TOOLKIT_DIRS = ("skills", "agents", "commands", "hooks", "plugins")
# Vendored upstream mirror: its links keep the upstream site's extensionless paths.
TOOLKIT_SKIP_PREFIXES = ("skills/programming/programming/references/go/google-style-guide/",)
# Inline links and images: [text](target) / ![alt](target "title").
TOOLKIT_LINK = re.compile(r"\[[^\]]*\]\(<?([^)\s>]+)>?(?:\s+\"[^\"]*\")?\)")
FENCE = re.compile(r"^\s*(`{3,}|~{3,})")
INLINE_CODE = re.compile(r"(`+).*?\1")
SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")


def repo_paths(root: Path) -> set[str]:
    """Every file and directory under root as a POSIX relative path.

    In a git checkout: tracked plus untracked-not-ignored files, so a link to a
    gitignored local file fails here as it would in CI. Otherwise: a full walk.
    """
    names: list[str] = []
    try:
        listed = subprocess.run(
            ["git", "-C", str(root), "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=60,
            check=True,
        ).stdout
        names = [n for n in listed.split("\0") if n]
    except (OSError, subprocess.SubprocessError, UnicodeDecodeError):
        names = []
    if not names:
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = sorted(d for d in dirnames if d not in {".git", "node_modules"})
            rel = Path(dirpath).relative_to(root).as_posix()
            for f in filenames:
                names.append(f if rel == "." else f"{rel}/{f}")
    paths: set[str] = set()
    for name in names:
        if not (root / name).is_file():
            continue  # tracked but deleted in the working tree
        paths.add(name)
        parent = posixpath.dirname(name)
        while parent and parent not in paths:
            paths.add(parent)
            parent = posixpath.dirname(parent)
    return paths


def markdown_link_targets(text: str) -> list[tuple[int, str]]:
    """(line, target) for each markdown link outside fenced blocks and inline code."""
    found: list[tuple[int, str]] = []
    fence: str | None = None
    for lineno, line in enumerate(text.splitlines(), 1):
        m = FENCE.match(line)
        if m:
            marker = m.group(1)
            if fence is None:
                fence = marker[0] * len(marker)
            elif marker.startswith(fence):
                fence = None
            continue
        if fence is not None:
            continue
        for link in TOOLKIT_LINK.finditer(INLINE_CODE.sub("", line)):
            found.append((lineno, link.group(1)))
    return found


def check_toolkit_link(source: str, raw_target: str, paths: set[str]) -> str | None:
    """Return a failure reason, or None when the link resolves (or is not a repo link)."""
    if SCHEME.match(raw_target) or raw_target.startswith("#"):
        return None
    bare = strip_anchor(raw_target).split("?", 1)[0].strip()
    if not bare or is_template(bare):
        return None
    if bare.startswith("/"):
        resolved = posixpath.normpath(bare.lstrip("/"))
    else:
        resolved = posixpath.normpath(posixpath.join(posixpath.dirname(source), bare))
    if resolved == ".." or resolved.startswith("../"):
        return f"resolves outside the repo ({resolved})"
    if resolved == "adr" or resolved.startswith("adr/"):
        return f"links into gitignored adr/ ({resolved}); cite the ADR by name"
    if resolved not in paths:
        return f"missing ({resolved})"
    return None


def check_toolkit(root: Path = REPO_ROOT) -> tuple[int, list[dict[str, str]]]:
    """Return (links checked, broken links) for markdown under TOOLKIT_DIRS."""
    paths = repo_paths(root)
    checked = 0
    broken: list[dict[str, str]] = []
    sources = sorted(
        p for p in paths if p.endswith(".md") and p.split("/", 1)[0] in TOOLKIT_DIRS and (root / p).is_file()
    )
    for source in sources:
        if source.startswith(TOOLKIT_SKIP_PREFIXES):
            continue
        text = (root / source).read_text(encoding="utf-8", errors="replace")
        for lineno, target in markdown_link_targets(text):
            checked += 1
            reason = check_toolkit_link(source, target, paths)
            if reason:
                broken.append({"source": f"{source}:{lineno}", "target": target, "resolved": reason})
    return checked, broken


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="emit JSON output")
    parser.add_argument(
        "--scope",
        choices=("docs", "toolkit"),
        default="docs",
        help="docs: docs/ and root guides; toolkit: markdown links in skills/, agents/, commands/, hooks/, plugins/",
    )
    args = parser.parse_args()

    if args.scope == "toolkit":
        checked, broken_links = check_toolkit(REPO_ROOT)
        if args.json:
            print(json.dumps({"checked": checked, "broken": broken_links}, indent=2))
        else:
            print(f"Checked {checked} toolkit markdown links.")
            for b in broken_links:
                print(f"  {b['source']}: {b['target']} -> {b['resolved']}")
            print(f"\nBroken: {len(broken_links)}" if broken_links else "All links resolve.")
        return 1 if broken_links else 0

    broken: list[dict[str, str]] = []
    checked = 0

    for md in collect_markdown_files():
        text = md.read_text(encoding="utf-8", errors="replace")
        rel = md.relative_to(REPO_ROOT)
        for match in MD_LINK.finditer(text):
            target = match.group(1)
            ok, info = check_link(md, target)
            checked += 1
            if not ok:
                broken.append({"source": str(rel), "target": target, "resolved": info})
        # Backtick repo-paths are written as repo-root-relative idiomatically
        for match in BACKTICK_PATH.finditer(text):
            target = match.group(1)
            ok, info = check_link(md, target, from_repo_root=True)
            if not ok and md.parent != REPO_ROOT:
                # A guide inside a subdirectory (hooks/README.md) may name paths relative to itself.
                ok = check_link(md, target)[0]
            checked += 1
            if not ok:
                broken.append({"source": str(rel), "target": target, "resolved": info})

    if args.json:
        print(json.dumps({"checked": checked, "broken": broken}, indent=2))
    else:
        print(f"Checked {checked} links across {len(collect_markdown_files())} files.")
        if broken:
            print(f"\nBroken: {len(broken)}")
            for b in broken:
                print(f"  {b['source']}: {b['target']} -> {b['resolved']}")
        else:
            print("All links resolve.")

    return 1 if broken else 0


if __name__ == "__main__":
    sys.exit(main())
