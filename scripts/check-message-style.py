#!/usr/bin/env python3
"""Block commit subjects and PR titles that break the house style in AGENTS.md ("Writing style").

A PR title becomes the squash commit subject on main, so both get the same check:
no type prefix such as ``feat:``, no capitalized first word, no trailing period.
Past tense stays a judgment call: a script cannot tell it reliably.

Modes (exit 1 on a finding, 0 when clean):
  --message-file F   a commit message (git commit-msg hook); checks the subject line
  --title-file F     a PR title (- reads stdin)
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

TYPE_PREFIX = re.compile(
    r"^(?:feat|fix|docs?|chore|refactor|tests?|ci|perf|style|build|revert)(?:\([^)]*\))?!?:(?!:)\s*", re.IGNORECASE
)
# "Fix", "A", "Don't", and "Re-ran", not an acronym or a name such as "AGENTS.md", "CI", or "GitHub".
CAPITALIZED = re.compile(r"^[A-Z][a-z]*(?:['\u2019-][a-z]+)*(?![\w+#-]|\.\w|/[A-Z])")
PR_NUMBER = re.compile(r"\s*\(#\d+\)$")
# Git writes these subjects itself.
GENERATED = re.compile(
    r"^(?:Merge (?:(?:remote-tracking )?branch(?:es)? '|tag '|commit '|pull request #)|Revert \"|Reapply \"|fixup! |squash! |amend! )"
)


def style_findings(subject: str) -> list[str]:
    """Return how a subject or title breaks the style, or an empty list."""
    subject = PR_NUMBER.sub("", subject.strip())
    if not subject or GENERATED.match(subject):
        return []
    out = []
    if TYPE_PREFIX.match(subject):
        out.append("drop the type prefix (feat:, fix:, docs(...):)")
        subject = TYPE_PREFIX.sub("", subject)
    if CAPITALIZED.match(subject):
        out.append("start in lowercase")
    if subject.endswith(".") and not subject.endswith(".."):
        out.append("drop the trailing period")
    return out


def subject_of(message: str) -> str:
    """The first line that git keeps: not blank and not a comment."""
    return next((line for line in message.splitlines() if line.strip() and not line.startswith("#")), "")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--message-file")
    mode.add_argument("--title-file")
    args = parser.parse_args(argv)
    source = args.message_file or args.title_file
    text = sys.stdin.read() if source == "-" else Path(source).read_text(encoding="utf-8", errors="replace")
    findings = style_findings(subject_of(text))
    for finding in findings:
        print(f"MESSAGE-STYLE {finding}", file=sys.stderr)
    if findings:
        print("blocked: write one lowercase past-tense sentence, e.g. 'fixed the stale routing map'", file=sys.stderr)
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
