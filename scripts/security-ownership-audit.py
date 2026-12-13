#!/usr/bin/env python3
"""Git ownership and bus-factor security auditor.

Computes recency-weighted file ownership from git history, evaluates bus factor
for sensitive paths, and checks CODEOWNERS coverage.

Usage:
    python3 scripts/security-ownership-audit.py --repo .
    python3 scripts/security-ownership-audit.py --repo . --json --fail-on-orphans
    python3 scripts/security-ownership-audit.py --since-days 180 --half-life-days 60
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import math
import os
import re
import subprocess
import sys
import time
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

DEFAULT_SENSITIVE_PATTERNS: tuple[str, ...] = (
    "*auth*",
    "*security*",
    "*crypto*",
    "hooks/*",
    "*/hooks/*",
    ".github/workflows/*",
    "*deploy*",
    "*secret*",
    "*token*",
    "*rbac*",
    "*policy*",
)

CODEOWNERS_CANDIDATES: tuple[str, ...] = (
    ".github/CODEOWNERS",
    "CODEOWNERS",
    "docs/CODEOWNERS",
)

_COMMIT_MARKER = "@@@COMMIT@@@"
_BUS_FACTOR_THRESHOLD = 0.80


@dataclass(frozen=True)
class CodeownersRule:
    """Single parsed rule from a CODEOWNERS file."""

    pattern: str
    regex: re.Pattern[str]
    codeowners: tuple[str, ...]


def _normalize_path(raw_path: str) -> str:
    """Normalize a repository-relative path to POSIX form without leading ./."""
    norm = raw_path.strip().replace("\\", "/")
    while norm.startswith("./"):
        norm = norm[2:]
    return norm.lstrip("/")


def _compile_codeowners_pattern(pattern: str) -> re.Pattern[str]:
    """Compile a CODEOWNERS/gitignore-style pattern into a regex for POSIX paths."""
    raw = pattern.strip()
    anchored = raw.startswith("/")
    if anchored:
        raw = raw[1:]

    dir_only = raw.endswith("/")
    if dir_only:
        raw = raw[:-1]

    direct_children_only = not dir_only and raw.endswith("/*")
    if direct_children_only:
        raw = raw[:-2]

    has_slash = "/" in raw or direct_children_only

    # Convert glob tokens to regex pieces.
    parts: list[str] = []
    i = 0
    n = len(raw)
    while i < n:
        ch = raw[i]
        if ch == "*":
            if i + 1 < n and raw[i + 1] == "*":
                if i + 2 < n and raw[i + 2] == "/":
                    parts.append("(?:.*/)?")
                    i += 3
                else:
                    parts.append(".*")
                    i += 2
            else:
                parts.append("[^/]*")
                i += 1
        elif ch == "?":
            parts.append("[^/]")
            i += 1
        else:
            parts.append(re.escape(ch))
            i += 1

    body = "".join(parts)

    if raw == "*" and not direct_children_only:
        return re.compile(r"^[^/]+$" if anchored else r"^.*$")

    if anchored or has_slash:
        prefix = "^"
    else:
        prefix = "^(?:.*/)?"

    if dir_only:
        suffix = "/.*$"
    elif direct_children_only:
        suffix = "/[^/]+$"
    else:
        suffix = "(?:/.*)?$"

    return re.compile(prefix + body + suffix)


def find_codeowners_file(repo: Path) -> Path | None:
    """Return the first existing CODEOWNERS file in standard lookup order."""
    for rel in CODEOWNERS_CANDIDATES:
        candidate = repo / rel
        if candidate.is_file():
            return candidate
    return None


def parse_codeowners(codeowners_path: Path | None) -> list[CodeownersRule]:
    """Parse CODEOWNERS rules in file order (last matching rule wins)."""
    if codeowners_path is None or not codeowners_path.is_file():
        return []

    rules: list[CodeownersRule] = []
    text = codeowners_path.read_text(encoding="utf-8", errors="replace")
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        # Strip inline comments if preceded by whitespace.
        tokens: list[str] = []
        for token in line.split():
            if token.startswith("#"):
                break
            tokens.append(token)
        if not tokens:
            continue
        pattern = tokens[0]
        codeowners = tuple(tokens[1:])
        rules.append(
            CodeownersRule(
                pattern=pattern,
                regex=_compile_codeowners_pattern(pattern),
                codeowners=codeowners,
            )
        )
    return rules


def resolve_codeowners(path: str, rules: list[CodeownersRule]) -> list[str]:
    """Return effective CODEOWNERS list for a POSIX repo-relative path."""
    norm = _normalize_path(path)
    matched: tuple[str, ...] = ()
    for rule in rules:
        if rule.regex.match(norm):
            matched = rule.codeowners
    return list(matched)


def is_sensitive_path(path: str, patterns: tuple[str, ...] | list[str]) -> bool:
    """Return True if path matches any sensitive glob pattern (case-insensitive)."""
    norm_lower = _normalize_path(path).lower()
    return any(fnmatch.fnmatchcase(norm_lower, pat.strip().lower()) for pat in patterns)


def _git_env() -> dict[str, str]:
    """Build subprocess environment with GIT_OPTIONAL_LOCKS disabled."""
    env = os.environ.copy()
    env["GIT_OPTIONAL_LOCKS"] = "0"
    return env


def list_tracked_files(repo: Path) -> list[str]:
    """Return sorted POSIX paths of all files currently tracked by git."""
    proc = subprocess.run(
        ["git", "-C", str(repo), "ls-files", "-z", "--"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=_git_env(),
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"git ls-files failed: {proc.stderr.strip()}")
    if not proc.stdout:
        return []
    files = [_normalize_path(p) for p in proc.stdout.split("\0") if p]
    return sorted(set(files))


def compute_bus_factor(author_weights: dict[str, float], threshold: float = _BUS_FACTOR_THRESHOLD) -> int:
    """Minimum number of authors covering >= threshold share of total weight."""
    positive = sorted(
        ((w, author) for author, w in author_weights.items() if w > 0.0),
        key=lambda item: (-item[0], item[1]),
    )
    total = sum(w for w, _ in positive)
    if total <= 0.0:
        return 0
    cutoff = total * threshold - 1e-12
    acc = 0.0
    count = 0
    for weight, _ in positive:
        acc += weight
        count += 1
        if acc >= cutoff:
            return count
    return count


def collect_ownership(
    repo: Path,
    since_days: int,
    half_life_days: float,
    max_commit_files: int,
    now_ts: float | None = None,
) -> tuple[dict[str, dict[str, float]], dict[str, int], int, int]:
    """Run git log and compute recency-weighted author touches per file.

    Returns:
        (file_author_weights, file_touches, commits_analyzed, commits_skipped)
    """
    current_ts = time.time() if now_ts is None else now_ts
    since_epoch = max(0, int(current_ts - since_days * 86400))

    cmd = [
        "git",
        "-c",
        "core.quotepath=false",
        "-C",
        str(repo),
        "log",
        f"--since={since_epoch}",
        "--numstat",
        "--no-renames",
        f"--format={_COMMIT_MARKER}%H%x1f%ae%x1f%an%x1f%at",
        "--",
    ]
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=_git_env(),
        check=False,
    )
    if proc.returncode != 0:
        stderr_lower = proc.stderr.lower()
        if "does not have any commits yet" in stderr_lower or "bad default revision" in stderr_lower:
            return {}, {}, 0, 0
        raise RuntimeError(f"git log failed: {proc.stderr.strip()}")

    file_author_weights: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    file_touches: dict[str, int] = defaultdict(int)
    commits_analyzed = 0
    commits_skipped = 0

    current_author = ""
    current_commit_ts = current_ts
    current_files: list[str] = []
    in_commit = False

    def _flush_commit() -> None:
        nonlocal commits_analyzed, commits_skipped
        if not in_commit:
            return
        unique_files = list(dict.fromkeys(current_files))
        if len(unique_files) > max_commit_files:
            commits_skipped += 1
            return
        commits_analyzed += 1
        age_days = max(0.0, (current_ts - current_commit_ts) / 86400.0)
        weight = math.exp(-math.log(2.0) * age_days / half_life_days)
        for fpath in unique_files:
            file_author_weights[fpath][current_author] += weight
            file_touches[fpath] += 1

    for raw_line in proc.stdout.splitlines():
        if raw_line.startswith(_COMMIT_MARKER):
            _flush_commit()
            payload = raw_line[len(_COMMIT_MARKER) :]
            parts = payload.split("\x1f")
            if len(parts) >= 4:
                _sha, email, name, ts_str = parts[0], parts[1], parts[2], parts[3]
                current_author = email.strip().lower() or name.strip().lower() or "unknown"
                try:
                    current_commit_ts = float(ts_str)
                except ValueError:
                    current_commit_ts = current_ts
                current_files = []
                in_commit = True
            else:
                in_commit = False
            continue

        if not in_commit or not raw_line.strip():
            continue

        fields = raw_line.split("\t", 2)
        if len(fields) == 3:
            file_path = _normalize_path(fields[2])
            if file_path:
                current_files.append(file_path)

    _flush_commit()
    return dict(file_author_weights), dict(file_touches), commits_analyzed, commits_skipped


def audit_repository(
    repo: Path,
    since_days: int = 365,
    half_life_days: float = 90.0,
    max_commit_files: int = 100,
    sensitive_patterns: tuple[str, ...] | list[str] = DEFAULT_SENSITIVE_PATTERNS,
    now_ts: float | None = None,
) -> dict:
    """Audit git ownership, bus factor, and CODEOWNERS coverage for sensitive paths."""
    repo_resolved = repo.resolve()
    tracked_files = list_tracked_files(repo_resolved)
    weights_map, touches_map, commits_analyzed, commits_skipped = collect_ownership(
        repo_resolved,
        since_days=since_days,
        half_life_days=half_life_days,
        max_commit_files=max_commit_files,
        now_ts=now_ts,
    )

    codeowners_path = find_codeowners_file(repo_resolved)
    codeowners_rules = parse_codeowners(codeowners_path)
    codeowners_rel = codeowners_path.relative_to(repo_resolved).as_posix() if codeowners_path is not None else None

    file_records: list[dict] = []
    dir_stats: dict[str, dict] = {}

    for path in tracked_files:
        if not is_sensitive_path(path, sensitive_patterns):
            continue

        author_weights = dict(weights_map.get(path, {}))
        total_weight = sum(author_weights.values())
        bus_factor = compute_bus_factor(author_weights)
        codeowners = resolve_codeowners(path, codeowners_rules)

        reasons: list[str] = []
        if bus_factor <= 1:
            reasons.append("bus_factor<=1")
        if not codeowners:
            reasons.append("missing_codeowners")

        sorted_authors = sorted(
            author_weights.items(),
            key=lambda item: (-item[1], item[0]),
        )
        top_authors = [
            {
                "author": author,
                "weight": round(weight, 4),
                "share": round(weight / total_weight, 4) if total_weight > 0.0 else 0.0,
            }
            for author, weight in sorted_authors[:5]
        ]

        orphaned = bool(reasons)
        file_records.append(
            {
                "path": path,
                "sensitive": True,
                "bus_factor": bus_factor,
                "total_weight": round(total_weight, 4),
                "touches": touches_map.get(path, 0),
                "top_authors": top_authors,
                "codeowners": codeowners,
                "orphaned": orphaned,
                "reasons": reasons,
            }
        )

        parent = Path(path).parent.as_posix()
        dir_key = "." if parent in ("", ".") else parent
        entry = dir_stats.setdefault(
            dir_key,
            {
                "directory": dir_key,
                "sensitive_files": 0,
                "min_bus_factor": bus_factor,
                "orphaned_files": 0,
            },
        )
        entry["sensitive_files"] += 1
        entry["min_bus_factor"] = min(entry["min_bus_factor"], bus_factor)
        if orphaned:
            entry["orphaned_files"] += 1

    orphaned_count = sum(1 for rec in file_records if rec["orphaned"])
    directories = [dir_stats[k] for k in sorted(dir_stats)]

    return {
        "repo": repo_resolved.as_posix(),
        "since_days": since_days,
        "half_life_days": half_life_days,
        "max_commit_files": max_commit_files,
        "codeowners_file": codeowners_rel,
        "sensitive_patterns": list(sensitive_patterns),
        "summary": {
            "tracked_files": len(tracked_files),
            "sensitive_files": len(file_records),
            "orphaned_sensitive_files": orphaned_count,
            "commits_analyzed": commits_analyzed,
            "commits_skipped": commits_skipped,
        },
        "files": file_records,
        "directories": directories,
    }


def format_markdown(report: dict) -> str:
    """Render a concise Markdown summary table from an audit report."""
    summary = report["summary"]
    lines = [
        "# Security Ownership Audit",
        "",
        f"- **Repo**: `{report['repo']}`",
        f"- **Window**: last {report['since_days']} days (half-life {report['half_life_days']}d, max commit files {report['max_commit_files']})",
        f"- **CODEOWNERS**: `{report['codeowners_file']}`"
        if report["codeowners_file"]
        else "- **CODEOWNERS**: none found",
        f"- **Summary**: {summary['sensitive_files']} sensitive file(s) ({summary['orphaned_sensitive_files']} flagged), "
        f"{summary['commits_analyzed']} commit(s) analyzed, {summary['commits_skipped']} skipped",
        "",
    ]

    if not report["files"]:
        lines.append("No sensitive files matched the configured patterns.")
        return "\n".join(lines) + "\n"

    lines.extend(
        [
            "| Path | Bus Factor | Top Author | CODEOWNERS | Status |",
            "| --- | ---: | --- | --- | --- |",
        ]
    )
    for rec in report["files"]:
        if rec["top_authors"]:
            top = rec["top_authors"][0]
            top_str = f"{top['author']} ({round(top['share'] * 100)}%)"
        else:
            top_str = "none"
        codeowners_str = ", ".join(rec["codeowners"]) if rec["codeowners"] else "MISSING"
        status = f"FLAGGED ({', '.join(rec['reasons'])})" if rec["orphaned"] else "OK"
        lines.append(f"| `{rec['path']}` | {rec['bus_factor']} | {top_str} | {codeowners_str} | {status} |")

    return "\n".join(lines) + "\n"


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Audit git ownership, bus factor, and CODEOWNERS coverage on sensitive paths.",
    )
    parser.add_argument(
        "--repo",
        default=".",
        help="Path to the git repository to audit (default: .)",
    )
    parser.add_argument(
        "--since-days",
        type=int,
        default=365,
        help="Git log lookback window in days (default: 365)",
    )
    parser.add_argument(
        "--half-life-days",
        type=float,
        default=90.0,
        help="Exponential decay half-life in days for touch recency weighting (default: 90.0)",
    )
    parser.add_argument(
        "--max-commit-files",
        type=int,
        default=100,
        help="Skip commits touching more than this many files (default: 100)",
    )
    parser.add_argument(
        "--sensitive-pattern",
        action="append",
        default=None,
        help="Glob pattern for sensitive paths (repeatable; overrides built-in defaults when specified)",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Emit deterministic JSON output instead of Markdown",
    )
    parser.add_argument(
        "--fail-on-orphans",
        action="store_true",
        help="Exit with code 1 if any sensitive path has bus factor <= 1 or missing CODEOWNERS",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    if args.since_days < 1:
        parser.error("--since-days must be >= 1")
    if args.half_life_days <= 0:
        parser.error("--half-life-days must be > 0")
    if args.max_commit_files < 1:
        parser.error("--max-commit-files must be >= 1")

    patterns = tuple(args.sensitive_pattern) if args.sensitive_pattern else DEFAULT_SENSITIVE_PATTERNS
    try:
        report = audit_repository(
            repo=Path(args.repo),
            since_days=args.since_days,
            half_life_days=args.half_life_days,
            max_commit_files=args.max_commit_files,
            sensitive_patterns=patterns,
        )
    except RuntimeError as exc:
        print(f"[ownership-audit] ERROR: {exc}", file=sys.stderr)
        return 2

    if args.as_json:
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        sys.stdout.write(format_markdown(report))

    if args.fail_on_orphans and report["summary"]["orphaned_sensitive_files"] > 0:
        return 1
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(1)
