#!/usr/bin/env python3
"""Session handoff drift and staleness checker.

Reads a saved handoff markdown document (YAML frontmatter and/or markdown
``Key: value`` lines) and compares recorded commit, branch, timestamp, and file
list against the current Git repository state.

Exit codes:
  0  FRESH   (no drift and within max age)
  1  STALE   (max age exceeded only) or DRIFTED (branch/commit/file drift)
  2  Usage, I/O, or Git error
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_SAFE_REF_RE = re.compile(r"^[A-Za-z0-9._/@{}\-]+$")
_MD_KV_RE = re.compile(r"^\s*(?:[-*]\s+)?(?:\*\*)?([A-Za-z][A-Za-z0-9 _-]*)(?:\*\*)?\s*:\s*(.*)$")
_BULLET_RE = re.compile(r"^\s*[-*]\s+(.+?)\s*$")


class HandoffError(Exception):
    """Raised on invalid CLI arguments, unreadable files, or Git errors."""


@dataclass
class HandoffMetadata:
    """Extracted metadata from a handoff markdown file."""

    commit: str | None = None
    branch: str | None = None
    created_at: str | None = None
    files: list[str] = field(default_factory=list)
    timestamp_source: str = "file_mtime"


def _git_env() -> dict[str, str]:
    env = os.environ.copy()
    env["GIT_OPTIONAL_LOCKS"] = "0"
    return env


def _run_git(cwd: Path, args: list[str]) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            ["git", *args],
            cwd=str(cwd),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=_git_env(),
            shell=False,
            check=False,
        )
    except OSError as exc:
        raise HandoffError(f"failed to run git: {exc}") from exc


def _strip_scalar(raw: str) -> str:
    val = raw.strip()
    if len(val) >= 2 and ((val[0] == '"' and val[-1] == '"') or (val[0] == "'" and val[-1] == "'")):
        val = val[1:-1].strip()
    if len(val) >= 2 and val[0] == "`" and val[-1] == "`":
        val = val[1:-1].strip()
    return val


def _parse_inline_list(raw: str) -> list[str]:
    text = raw.strip()
    if not text:
        return []
    if text.startswith("[") and text.endswith("]"):
        text = text[1:-1]
    items: list[str] = []
    for part in text.split(","):
        cleaned = _strip_scalar(part)
        if cleaned:
            items.append(cleaned)
    return items


def _parse_frontmatter(lines: list[str]) -> tuple[dict[str, Any], int]:
    """Parse minimal YAML frontmatter without third-party dependencies.

    Returns (parsed_dict, body_start_index).
    """
    if not lines or lines[0].strip() != "---":
        return {}, 0

    end_idx: int | None = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            end_idx = idx
            break
    if end_idx is None:
        return {}, 0

    data: dict[str, Any] = {}
    current_list_key: str | None = None

    for line in lines[1:end_idx]:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if current_list_key is not None and re.match(r"^\s*-\s+", line):
            item = _strip_scalar(re.sub(r"^\s*-\s+", "", line))
            if item:
                data.setdefault(current_list_key, []).append(item)
            continue

        current_list_key = None
        if ":" not in line:
            continue
        key_raw, val_raw = line.split(":", 1)
        key = key_raw.strip().lower().replace("-", "_")
        val = val_raw.strip()

        if key == "files":
            if not val:
                data["files"] = []
                current_list_key = "files"
            else:
                data["files"] = _parse_inline_list(val)
        else:
            cleaned = _strip_scalar(val)
            if cleaned:
                data[key] = cleaned

    return data, end_idx + 1


def parse_handoff_markdown(content: str) -> HandoffMetadata:
    """Extract commit, branch, created_at, and files from frontmatter and/or body."""
    lines = content.splitlines()
    fm, body_start = _parse_frontmatter(lines)

    meta = HandoffMetadata()
    for commit_key in ("commit", "sha", "base_sha", "head"):
        if commit_key in fm and isinstance(fm[commit_key], str):
            meta.commit = fm[commit_key]
            break
    if "branch" in fm and isinstance(fm["branch"], str):
        meta.branch = fm["branch"]
    for date_key in ("created_at", "date", "timestamp"):
        if date_key in fm and isinstance(fm[date_key], str):
            meta.created_at = fm[date_key]
            meta.timestamp_source = "metadata"
            break
    if "files" in fm and isinstance(fm["files"], list):
        meta.files.extend(str(f) for f in fm["files"] if str(f).strip())

    # Scan markdown body for any fields not already populated
    body_lines = lines[body_start:]
    idx = 0
    while idx < len(body_lines):
        line = body_lines[idx]
        match = _MD_KV_RE.match(line)
        if not match:
            idx += 1
            continue

        key = match.group(1).strip().lower().replace(" ", "_").replace("-", "_")
        val_raw = match.group(2).strip()
        val = _strip_scalar(val_raw)

        if key in ("commit", "sha", "base_sha", "head") and not meta.commit and val:
            meta.commit = _strip_scalar(val.split()[0])
        elif key == "branch" and not meta.branch and val:
            meta.branch = _strip_scalar(val.split()[0])
        elif key in ("date", "created", "created_at", "timestamp") and not meta.created_at and val:
            meta.created_at = val
            meta.timestamp_source = "metadata"
        elif key == "files" and not meta.files:
            if val_raw:
                meta.files.extend(_parse_inline_list(val_raw))
            else:
                j = idx + 1
                while j < len(body_lines):
                    bmatch = _BULLET_RE.match(body_lines[j])
                    if not bmatch:
                        break
                    item = _strip_scalar(bmatch.group(1))
                    if item:
                        meta.files.append(item)
                    j += 1
                idx = j
                continue
        idx += 1

    # Deduplicate files preserving order
    seen: set[str] = set()
    unique_files: list[str] = []
    for f in meta.files:
        if f not in seen:
            seen.add(f)
            unique_files.append(f)
    meta.files = unique_files
    return meta


def _parse_timestamp(raw: str) -> datetime | None:
    text = raw.strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _is_safe_ref(ref: str) -> bool:
    return bool(ref) and not ref.startswith("-") and bool(_SAFE_REF_RE.match(ref))


def _is_safe_relpath(repo_path: Path, rel: str) -> bool:
    if not rel or rel.startswith("-") or "\x00" in rel:
        return False
    candidate = Path(rel)
    if candidate.is_absolute():
        return False
    try:
        resolved = (repo_path / candidate).resolve()
        resolved.relative_to(repo_path.resolve())
    except (ValueError, OSError):
        return False
    return True


def check_handoff(
    handoff_file: str,
    repo_arg: str = ".",
    max_age_hours: float = 24.0,
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """Evaluate drift and staleness of a handoff file against the Git repo."""
    if max_age_hours < 0:
        raise HandoffError("--max-age-hours must be >= 0")

    handoff_path = Path(handoff_file)
    if not handoff_path.exists() or not handoff_path.is_file():
        raise HandoffError(f"handoff file not found: {handoff_file}")

    try:
        content = handoff_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise HandoffError(f"cannot read handoff file {handoff_file}: {exc}") from exc

    repo_path = Path(repo_arg).resolve()
    if not repo_path.exists() or not repo_path.is_dir():
        raise HandoffError(f"repository path does not exist or is not a directory: {repo_arg}")

    head_res = _run_git(repo_path, ["rev-parse", "HEAD"])
    if head_res.returncode != 0:
        detail = head_res.stderr.strip() or head_res.stdout.strip() or "not a git repository"
        raise HandoffError(f"git rev-parse HEAD failed in {repo_path}: {detail}")
    current_commit = head_res.stdout.strip()

    branch_res = _run_git(repo_path, ["rev-parse", "--abbrev-ref", "HEAD"])
    current_branch = branch_res.stdout.strip() if branch_res.returncode == 0 else ""

    meta = parse_handoff_markdown(content)
    reasons: list[str] = []

    # 1. Branch drift
    branch_changed = bool(meta.branch) and meta.branch != current_branch
    if branch_changed:
        reasons.append(f"branch changed: recorded {meta.branch!r}, current {current_branch!r}")

    # 2. Commit drift
    commit_missing = False
    commit_diverged = False
    commits_since: int | None = None

    if meta.commit:
        if not _is_safe_ref(meta.commit):
            commit_missing = True
            reasons.append(f"recorded commit ref is invalid: {meta.commit!r}")
        else:
            exists_res = _run_git(repo_path, ["cat-file", "-e", f"{meta.commit}^{{commit}}"])
            if exists_res.returncode != 0:
                commit_missing = True
                reasons.append(f"recorded commit not found in repo: {meta.commit}")
            else:
                count_res = _run_git(repo_path, ["rev-list", "--count", f"{meta.commit}..HEAD", "--"])
                if count_res.returncode == 0:
                    try:
                        commits_since = int(count_res.stdout.strip())
                    except ValueError:
                        commits_since = None
                anc_res = _run_git(repo_path, ["merge-base", "--is-ancestor", meta.commit, "HEAD"])
                if anc_res.returncode != 0:
                    commit_diverged = True
                    reasons.append(f"recorded commit {meta.commit} is not an ancestor of HEAD")
                if commits_since is not None and commits_since > 0:
                    reasons.append(f"{commits_since} commit(s) landed since {meta.commit}")

    # 3. File drift
    changed_files: list[str] = []
    deleted_files: list[str] = []
    invalid_files: list[str] = []

    for rel in meta.files:
        if not _is_safe_relpath(repo_path, rel):
            invalid_files.append(rel)
            reasons.append(f"recorded file path invalid or outside repo: {rel}")
            continue
        target = repo_path / rel
        if not target.exists():
            deleted_files.append(rel)
            continue

        file_changed = False
        if meta.commit and not commit_missing and _is_safe_ref(meta.commit):
            diff_res = _run_git(repo_path, ["diff", "--name-only", f"{meta.commit}..HEAD", "--", rel])
            if diff_res.returncode == 0 and diff_res.stdout.strip():
                file_changed = True

        if not file_changed:
            wt_diff = _run_git(repo_path, ["status", "--porcelain", "--", rel])
            if wt_diff.returncode == 0 and wt_diff.stdout.strip():
                file_changed = True

        if file_changed:
            changed_files.append(rel)

    if changed_files:
        reasons.append(f"recorded file(s) modified: {', '.join(changed_files)}")
    if deleted_files:
        reasons.append(f"recorded file(s) deleted: {', '.join(deleted_files)}")

    # 4. Age check
    now = now_utc or datetime.now(timezone.utc)
    created_dt = _parse_timestamp(meta.created_at) if meta.created_at else None
    timestamp_source = meta.timestamp_source
    if created_dt is None:
        mtime = handoff_path.stat().st_mtime
        created_dt = datetime.fromtimestamp(mtime, tz=timezone.utc)
        timestamp_source = "file_mtime"

    age_hours = max(0.0, (now - created_dt).total_seconds() / 3600.0)
    expired = age_hours > max_age_hours
    if expired:
        reasons.append(f"handoff age {age_hours:.1f}h exceeds max {max_age_hours:.1f}h")

    drifted = bool(
        branch_changed
        or commit_missing
        or commit_diverged
        or (commits_since is not None and commits_since > 0)
        or changed_files
        or deleted_files
        or invalid_files
    )

    if drifted:
        verdict = "DRIFTED"
    elif expired:
        verdict = "STALE"
    else:
        verdict = "FRESH"

    return {
        "verdict": verdict,
        "handoff_file": str(handoff_path.resolve()),
        "repo": str(repo_path),
        "recorded": {
            "commit": meta.commit,
            "branch": meta.branch,
            "created_at": created_dt.isoformat(),
            "timestamp_source": timestamp_source,
            "files": meta.files,
        },
        "current": {
            "commit": current_commit,
            "branch": current_branch,
        },
        "checks": {
            "branch_changed": branch_changed,
            "commit_missing": commit_missing,
            "commit_diverged": commit_diverged,
            "commits_since": commits_since,
            "changed_files": changed_files,
            "deleted_files": deleted_files,
            "age_hours": round(age_hours, 2),
            "max_age_hours": max_age_hours,
            "expired": expired,
        },
        "reasons": reasons,
    }


def _format_human(result: dict[str, Any]) -> str:
    lines = [
        f"Verdict: {result['verdict']}",
        f"Handoff: {result['handoff_file']}",
        f"Repo:    {result['repo']} ({result['current']['branch']} @ {result['current']['commit'][:12]})",
        f"Age:     {result['checks']['age_hours']:.2f}h (max {result['checks']['max_age_hours']:.2f}h)",
    ]
    if result["reasons"]:
        lines.append("Reasons:")
        for reason in result["reasons"]:
            lines.append(f"  - {reason}")
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="handoff-staleness.py",
        description="Check a session handoff markdown file for Git drift and age staleness.",
    )
    parser.add_argument("handoff_file", help="Path to handoff markdown file")
    parser.add_argument("--repo", default=".", help="Path to Git repository (default: .)")
    parser.add_argument(
        "--max-age-hours",
        type=float,
        default=24.0,
        help="Maximum handoff age in hours before marking STALE (default: 24)",
    )
    parser.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON output")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        result = check_handoff(args.handoff_file, repo_arg=args.repo, max_age_hours=args.max_age_hours)
    except HandoffError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if args.as_json:
        print(json.dumps(result, indent=2))
    else:
        print(_format_human(result))

    return 0 if result["verdict"] == "FRESH" else 1


if __name__ == "__main__":
    raise SystemExit(main())
