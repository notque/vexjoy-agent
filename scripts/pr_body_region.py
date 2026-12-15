#!/usr/bin/env python3
"""Keep a person's edits to a PR body: the agent owns only a marked region.

  wrap FILE                     print FILE's text inside the agent markers (new PR bodies)
  merge --current C --new N     print C with only its marked region replaced by N's text

`merge` refuses (exit 1) when C has no markers or more than one region: someone
removed or copied them, so the safe move is to edit by hand. Text outside the
markers, written or edited by a person, is kept byte for byte.

Usage in pr-workflow:
  gh pr view N --json body --jq .body > /tmp/current.md
  python3 ~/.claude/scripts/pr_body_region.py merge --current /tmp/current.md --new /tmp/new.md > /tmp/body.md
  gh pr edit N --body-file /tmp/body.md
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

BEGIN = "<!-- vexjoy:begin (agent-written; text outside these markers is kept on update) -->"
END = "<!-- vexjoy:end -->"
_BEGIN_PREFIX = "<!-- vexjoy:begin"


def wrap(text: str) -> str:
    return f"{BEGIN}\n{text.strip()}\n{END}\n"


def merge(current: str, new: str) -> str:
    """Replace the one marked region in `current`; raise ValueError when that isn't safe."""
    starts = [i for i in range(len(current)) if current.startswith(_BEGIN_PREFIX, i)]
    ends = [i for i in range(len(current)) if current.startswith(END, i)]
    if not starts or not ends:
        raise ValueError("no agent region in the current body; edit it by hand")
    if len(starts) > 1 or len(ends) > 1:
        raise ValueError("more than one agent region in the current body; edit it by hand")
    s, e = starts[0], ends[0]
    if e < s:
        raise ValueError("markers are out of order; edit it by hand")
    if new.lstrip().startswith(_BEGIN_PREFIX):
        new = new.split("\n", 1)[1] if "\n" in new else ""
        new = new.replace(END, "")
    return current[:s] + f"{BEGIN}\n{new.strip()}\n{END}" + current[e + len(END) :]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("wrap")
    p.add_argument("file")
    p = sub.add_parser("merge")
    p.add_argument("--current", required=True)
    p.add_argument("--new", required=True)
    args = ap.parse_args(argv)
    if args.cmd == "wrap":
        sys.stdout.write(wrap(Path(args.file).read_text(encoding="utf-8")))
        return 0
    try:
        out = merge(Path(args.current).read_text(encoding="utf-8"), Path(args.new).read_text(encoding="utf-8"))
    except ValueError as exc:
        print(f"pr_body_region: {exc}", file=sys.stderr)
        return 1
    sys.stdout.write(out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
