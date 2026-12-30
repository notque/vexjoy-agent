#!/usr/bin/env python3
"""Fail a test run that proved nothing: no report, too few tests that really ran, or any failure in it.

    python3 scripts/check-test-count.py results.xml --min 500

A skipped test did not run, so it does not count. Exit codes: 0 enough tests passed, 1 not, 2 wrong use.
"""

from __future__ import annotations

import argparse
import sys
import xml.etree.ElementTree as ET
from pathlib import Path


def count(path: Path) -> tuple[int, int, int]:
    """(passed, skipped, failed) from a JUnit report."""
    passed = skipped = failed = 0
    for case in ET.parse(path).getroot().iter("testcase"):
        tags = {child.tag for child in case}
        if tags & {"failure", "error"}:
            failed += 1
        elif "skipped" in tags:
            skipped += 1
        else:
            passed += 1
    return passed, skipped, failed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("report", type=Path)
    parser.add_argument("--min", type=int, required=True, help="the fewest tests that must have passed")
    args = parser.parse_args(argv)
    if args.min < 1:
        parser.error("--min must be at least 1")
    try:
        passed, skipped, failed = count(args.report)
    except (OSError, ET.ParseError) as exc:
        print(f"check-test-count: no readable report: {exc}", file=sys.stderr)
        return 1
    print(f"{passed} passed, {skipped} skipped, {failed} failed, at least {args.min} must pass")
    return 1 if failed or passed < args.min else 0


if __name__ == "__main__":
    sys.exit(main())
