#!/usr/bin/env python3
"""Efficiency metrics for agent runs: extract from transcripts, compare A/B arms.

Deterministic and stdlib only; no model calls. The parsers live in
``scripts/lib/efficiency.py``.

extract   Read one or more transcripts (Claude Code session JSONL or
          ``claude -p`` stream-json/json, Codex rollout JSONL, Antigravity
          transcript.jsonl) and print turn_count, tool_call_count, token
          counts, cache_read_ratio, cost_usd, and tokens_per_changed_file.
          A metric the format cannot supply prints as null with a reason.
          ``--record`` appends one telemetry_runs row per transcript to
          learning.db (set CLAUDE_LEARNING_DIR to point at a test DB).

compare   Judge a candidate arm against a baseline on pass rate plus token
          and turn cost. Each input is a JSON list (or JSONL) of rows with
          ``passed`` (bool) and either ``metrics`` or ``transcript`` (a path).
          Advisory: exit 0 unless ``--strict`` and the verdict is flagged
          (regressed or cost_up_no_gain).

Usage:
    python3 scripts/efficiency-report.py extract run.ndjson --changed-files 3
    python3 scripts/efficiency-report.py extract run.ndjson --repo /tmp/fixture --json
    python3 scripts/efficiency-report.py compare --baseline a.json --candidate b.json
    python3 scripts/efficiency-report.py compare --baseline a.json --candidate b.json --strict
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPTS_DIR.parent
sys.path.insert(0, str(SCRIPTS_DIR))

from lib import efficiency


def _git_changed_files(repo: Path, base: str | None) -> int | None:
    """Changed paths in ``repo``: tracked diff against ``base`` (or the worktree) plus untracked files."""
    try:
        if base:
            diff = subprocess.run(
                ["git", "-C", str(repo), "diff", "--name-only", base, "--"],
                capture_output=True,
                text=True,
                timeout=30,
                check=True,
            ).stdout
            untracked = subprocess.run(
                ["git", "-C", str(repo), "ls-files", "--others", "--exclude-standard"],
                capture_output=True,
                text=True,
                timeout=30,
                check=True,
            ).stdout
            return len({p for p in (diff + untracked).splitlines() if p.strip()})
        status = subprocess.run(
            ["git", "-C", str(repo), "status", "--porcelain=v1", "--untracked-files=all"],
            capture_output=True,
            text=True,
            timeout=30,
            check=True,
        ).stdout
        return efficiency.count_porcelain_paths(status)
    except (OSError, subprocess.SubprocessError) as exc:
        print(f"[efficiency-report] reason=git_changed_files_failed error={type(exc).__name__}", file=sys.stderr)
        return None


def _record(result: dict[str, Any], *, topic: str, key: str, source_path: str) -> bool:
    sys.path.insert(0, str(REPO_ROOT / "hooks" / "lib"))
    try:
        from learning_db_v2 import record_telemetry_run
    except ImportError as exc:
        print(f"[efficiency-report] reason=learning_db_import_failed error={exc}", file=sys.stderr)
        return False
    m = result["metrics"]
    try:
        record_telemetry_run(
            topic=topic,
            key=key,
            run_id=str(uuid.uuid4()),
            source="efficiency-report",
            token_count=m["total_tokens"],
            turn_count=m["turn_count"],
            tool_call_count=m["tool_call_count"],
            input_tokens=m["input_tokens"],
            output_tokens=m["output_tokens"],
            cache_read_tokens=m["cache_read_tokens"],
            cache_read_ratio=m["cache_read_ratio"],
            changed_files=m["changed_files"],
            cost_usd=m["cost_usd"],
            runtime=result["runtime"],
        )
    except Exception as exc:  # telemetry is best-effort; report and continue
        print(
            f"[efficiency-report] reason=record_failed path={source_path} error={type(exc).__name__}", file=sys.stderr
        )
        return False
    return True


def _print_extract(path: str, result: dict[str, Any]) -> None:
    print(f"{path}  runtime={result['runtime']} events={result['events']} parse_errors={result['parse_errors']}")
    for name in efficiency.METRIC_FIELDS:
        value = result["metrics"][name]
        shown = value if value is not None else f"null ({result['unknown'][name]})"
        print(f"  {name:<24} {shown}")


def cmd_extract(args: argparse.Namespace) -> int:
    changed = args.changed_files
    if changed is None and args.repo:
        changed = _git_changed_files(Path(args.repo), args.base)
    results = []
    failures = 0
    for raw in args.transcripts:
        path = Path(raw)
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            print(f"[efficiency-report] reason=read_failed path={raw} error={type(exc).__name__}", file=sys.stderr)
            failures += 1
            continue
        started = time.perf_counter()
        result = efficiency.extract_text(text, runtime=args.runtime, changed_files=changed)
        result["path"] = raw
        result["elapsed_ms"] = round((time.perf_counter() - started) * 1000, 2)
        if args.record:
            result["recorded"] = _record(result, topic=args.topic, key=args.key or path.stem, source_path=raw)
        results.append(result)
    if args.json:
        print(json.dumps(results if len(results) != 1 else results[0], indent=2))
    else:
        for result in results:
            _print_extract(result["path"], result)
    return 1 if failures else 0


def _load_rows(path: Path, runtime: str) -> list[dict[str, Any]]:
    text = path.read_text(encoding="utf-8")
    stripped = text.strip()
    if stripped.startswith("["):
        rows = json.loads(stripped)
    else:
        rows = [json.loads(line) for line in stripped.splitlines() if line.strip()]
    out = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        if "metrics" not in row and row.get("transcript"):
            transcript = Path(row["transcript"])
            if not transcript.is_absolute():
                transcript = path.parent / transcript
            extracted = efficiency.extract_text(
                transcript.read_text(encoding="utf-8", errors="replace"),
                runtime=runtime,
                changed_files=row.get("changed_files"),
            )
            row = {**row, "metrics": extracted["metrics"]}
        out.append(row)
    return out


def cmd_compare(args: argparse.Namespace) -> int:
    try:
        baseline = _load_rows(Path(args.baseline), args.runtime)
        candidate = _load_rows(Path(args.candidate), args.runtime)
    except (OSError, json.JSONDecodeError) as exc:
        print(f"[efficiency-report] reason=compare_input_failed error={exc}", file=sys.stderr)
        return 2
    report = efficiency.compare_arms(baseline, candidate, threshold=args.threshold)
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        b, c = report["baseline"], report["candidate"]
        print(f"{'metric':<24}{'baseline':>14}{'candidate':>14}{'delta':>10}")
        print(f"{'pass_rate':<24}{b['pass_rate']!s:>14}{c['pass_rate']!s:>14}{report['pass_rate_delta']!s:>10}")
        for name in efficiency.COST_METRICS:
            delta = report["relative_deltas"][name]
            shown = f"{delta:+.1%}" if delta is not None else "n/a"
            print(f"{name:<24}{b[name]!s:>14}{c[name]!s:>14}{shown:>10}")
        print(f"verdict: {report['verdict']} (threshold {report['threshold']:.0%})")
    return 1 if args.strict and report["flag"] else 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    ext = sub.add_parser("extract", help="metrics from transcripts")
    ext.add_argument("transcripts", nargs="+", help="transcript paths")
    ext.add_argument("--runtime", choices=("auto", *efficiency.RUNTIMES), default="auto")
    ext.add_argument("--changed-files", type=int, help="changed file count for tokens_per_changed_file")
    ext.add_argument("--repo", help="git repo to count changed files in (when --changed-files is absent)")
    ext.add_argument("--base", help="base ref for --repo (default: uncommitted changes)")
    ext.add_argument("--json", action="store_true")
    ext.add_argument("--record", action="store_true", help="append telemetry_runs rows to learning.db")
    ext.add_argument("--topic", default="eval", help="telemetry_runs topic for --record (default: eval)")
    ext.add_argument("--key", help="telemetry_runs key for --record (default: transcript file stem)")
    ext.set_defaults(func=cmd_extract)

    cmp_ = sub.add_parser("compare", help="baseline vs candidate on pass rate and cost")
    cmp_.add_argument("--baseline", required=True, help="JSON list or JSONL of baseline rows")
    cmp_.add_argument("--candidate", required=True, help="JSON list or JSONL of candidate rows")
    cmp_.add_argument("--runtime", choices=("auto", *efficiency.RUNTIMES), default="auto")
    cmp_.add_argument(
        "--threshold",
        type=float,
        default=efficiency.DEFAULT_COST_THRESHOLD,
        help="relative token/turn rise that counts as a cost increase (default 0.10)",
    )
    cmp_.add_argument("--json", action="store_true")
    cmp_.add_argument("--strict", action="store_true", help="exit 1 when the verdict is flagged")
    cmp_.set_defaults(func=cmd_compare)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
