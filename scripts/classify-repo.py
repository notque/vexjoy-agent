#!/usr/bin/env python3
"""
Classify the current git repository by who owns it, for PR workflow routing.

Types:
    protected-org  A work organization or host. A person approves the merge.
    personal       Under the user's own GitHub account, and not a fork.
    other          Anyone else's repository, a fork, or an unknown host.
    unknown        No remote.

Configuration lives in ~/.claude/vexjoy/config.json and is read through
hooks/lib/gh_account.py, the same reader the hooks use. PROTECTED_ORGS
(comma-separated) adds organizations for one session.

Usage:
    python3 scripts/classify-repo.py                      # JSON output
    python3 scripts/classify-repo.py --human              # Human-readable
    python3 scripts/classify-repo.py --type-only          # Just the type
    python3 scripts/classify-repo.py --check-protected    # Exit 0 if protected-org, 1 if not
    python3 scripts/classify-repo.py --set-work-orgs a,b  # Store the work organizations and hosts

Exit codes:
    0 = success (or repo is protected when --check-protected)
    1 = repo is not protected when --check-protected
    2 = error
"""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "hooks" / "lib"))

from gh_account import classify_repo, set_work_orgs

_TYPES = {"work": "protected-org", "local": "unknown"}


def classify() -> dict[str, str | None]:
    """Return the ``type`` of the repo in the current directory, its ``org``, and the ``reason``."""
    kind, org, reason = classify_repo(Path.cwd())
    return {"type": _TYPES.get(kind, kind), "org": org, "reason": reason}


def main() -> None:
    """Parse arguments and output repo classification."""
    parser = argparse.ArgumentParser(description="Classify git repo for PR workflow routing")
    parser.add_argument("--human", action="store_true", help="Human-readable output")
    parser.add_argument("--type-only", action="store_true", help="Print just the type")
    parser.add_argument("--check-protected", action="store_true", help="Exit 0 if protected-org, 1 if not")
    parser.add_argument("--set-work-orgs", metavar="A,B", help="Store the work organizations and hosts, then exit")
    args = parser.parse_args()

    if args.set_work_orgs is not None:
        print(f"work_orgs: {', '.join(set_work_orgs(args.set_work_orgs)) or 'none'}")
        return

    result = classify()

    if args.check_protected:
        sys.exit(0 if result["type"] == "protected-org" else 1)
    elif args.type_only:
        print(result["type"])
    elif args.human:
        print(f"Repo Type: {result['type']}")
        if result["org"]:
            print(f"Org: {result['org']}")
        print(f"Reason: {result['reason']}")
    else:
        print(json.dumps(result, indent=2))


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print(f"classify-repo: unexpected error: {e}", file=sys.stderr)
        sys.exit(2)
