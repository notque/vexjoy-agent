#!/usr/bin/env python3
"""Block claude.ai links and Claude attribution in commits, PR text, and added lines.

Owner, 2026-12-07, on a claude.ai link in a PR: "never. ever." Claude Code adds
a ``Claude-Session:`` trailer, a session URL in PR bodies, and "Generated with
Claude Code" / ``Co-Authored-By: Claude`` lines unless ``"attribution": false``
is set. The installer forces that setting; this script is the backstop.

Modes (exit 1 on a finding, 0 when clean; prints where, never the URL):
  --message-file F   a commit message (git commit-msg hook)
  --text-file F      PR or issue text (- reads stdin)
  --range A..B       CI: every commit message in the range and every added line in its diff
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

# A claude.ai or claude.com/code URL: session, share, chat, artifact, public links.
LINK = re.compile(
    r"(?i)(?:https?://)?(?:[\w-]+\.)?claude\.ai/[^\s)`'\"\]>]*|https?://claude\.com/(?:code|share|chat)\b"
)
ATTRIBUTION = re.compile(r"(?im)^\s*(?:claude-session:|co-authored-by:\s*claude\b|.*generated with \[?claude code)")


def message_findings(text: str) -> list[str]:
    """Findings for commit or PR text: links and attribution lines."""
    out = []
    for n, line in enumerate(text.splitlines(), 1):
        if line.startswith("#"):  # git strips comment lines from messages
            continue
        if LINK.search(line):
            out.append(f"line {n}: claude link")
        if ATTRIBUTION.search(line):
            out.append(f"line {n}: claude attribution")
    return out


def diff_findings(diff: str) -> list[str]:
    """Findings for added lines of a unified diff: links only (docs may name the rule)."""
    out, path = [], "?"
    for line in diff.splitlines():
        if line.startswith("+++ "):
            path = line[6:] if line.startswith("+++ b/") else line[4:]
        elif line.startswith("+") and LINK.search(line):
            out.append(f"{path}: added claude link")
    return out


def _git(*args: str) -> str:
    return subprocess.run(["git", *args], capture_output=True, text=True, check=True).stdout


def range_findings(rev_range: str) -> list[str]:
    out = []
    for sha in _git("rev-list", "--no-merges", rev_range).split():
        out += [f"commit {sha[:8]} {f}" for f in message_findings(_git("log", "-1", "--format=%B", sha))]
    out += diff_findings(
        _git("diff", "--no-color", "-U0", rev_range.replace("..", "...", 1) if "..." not in rev_range else rev_range)
    )
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--message-file")
    g.add_argument("--text-file")
    g.add_argument("--range")
    a = ap.parse_args(argv)
    if a.range:
        findings = range_findings(a.range)
    else:
        src = a.message_file or a.text_file
        text = sys.stdin.read() if src == "-" else Path(src).read_text(encoding="utf-8", errors="replace")
        findings = message_findings(text)
    for f in findings:
        print(f"CLAUDE-LINK {f}", file=sys.stderr)
    if findings:
        print("blocked: no claude.ai links or claude attribution, ever (owner, 2026-12-07)", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
