#!/usr/bin/env python3
"""Read-only Git worktree inventory and pruning-safety classifier.

Inspects all worktrees for a Git repository without modifying index, refs, or
working trees. Reports branch/HEAD status, dirty and untracked file counts,
ahead/behind counts against upstream and base branch, squash-merge status via
``git merge-tree --write-tree`` (which may write loose tree objects; degrades
safely on a read-only ``.git``), and a deterministic pruning recommendation for
each worktree.

Exit codes:
  0  Inventory completed
  2  Usage, path, or Git error
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

DEFAULT_BASE_CANDIDATES: tuple[str, ...] = (
    "origin/main",
    "main",
    "origin/master",
    "master",
)


class InventoryError(Exception):
    """Raised when repository or CLI arguments are invalid."""


@dataclass
class RawWorktree:
    """Parsed stanza from ``git worktree list --porcelain``."""

    path: str
    head: str = ""
    branch_ref: str = ""
    detached: bool = False
    bare: bool = False
    locked: bool = False
    locked_reason: str = ""
    prunable: bool = False
    prunable_reason: str = ""


@dataclass
class WorktreeRecord:
    """Evaluated status and recommendation for one worktree."""

    path: str
    is_main: bool
    exists: bool
    bare: bool
    detached: bool
    branch: str | None
    head: str
    locked: bool
    prunable: bool
    dirty_count: int
    untracked_count: int
    is_dirty: bool
    upstream: str | None
    ahead_upstream: int | None
    behind_upstream: int | None
    ahead_base: int | None
    behind_base: int | None
    merged_into_base: bool
    squash_merged: bool
    recommendation: str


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
        raise InventoryError(f"failed to run git: {exc}") from exc


def _validate_ref(ref: str, label: str = "ref") -> str:
    if not ref or ref.startswith("-") or any(ch.isspace() or ord(ch) < 32 for ch in ref):
        raise InventoryError(f"invalid {label}: {ref!r}")
    return ref


def _resolve_repo_paths(repo_arg: str) -> tuple[Path, Path]:
    repo_path = Path(repo_arg).resolve()
    if not repo_path.exists() or not repo_path.is_dir():
        raise InventoryError(f"repository path does not exist or is not a directory: {repo_arg}")

    res = _run_git(repo_path, ["rev-parse", "--git-common-dir"])
    if res.returncode != 0:
        detail = res.stderr.strip() or res.stdout.strip() or "not a git repository"
        raise InventoryError(f"git rev-parse failed in {repo_path}: {detail}")

    common_raw = res.stdout.strip()
    common_dir = Path(common_raw)
    if not common_dir.is_absolute():
        common_dir = (repo_path / common_dir).resolve()
    else:
        common_dir = common_dir.resolve()
    return repo_path, common_dir


def _ref_exists(repo_path: Path, ref: str) -> bool:
    _validate_ref(ref)
    res = _run_git(repo_path, ["rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"])
    return res.returncode == 0


def _detect_base_ref(repo_path: Path, requested_base: str | None) -> str | None:
    if requested_base is not None:
        _validate_ref(requested_base, label="base ref")
        if not _ref_exists(repo_path, requested_base):
            raise InventoryError(f"base ref not found: {requested_base}")
        return requested_base

    for candidate in DEFAULT_BASE_CANDIDATES:
        if _ref_exists(repo_path, candidate):
            return candidate
    return None


def parse_worktree_porcelain(output: str) -> list[RawWorktree]:
    """Parse ``git worktree list --porcelain`` stdout into RawWorktree entries."""
    entries: list[RawWorktree] = []
    current: RawWorktree | None = None

    for line in output.splitlines():
        if not line.strip():
            if current is not None:
                entries.append(current)
                current = None
            continue

        if line.startswith("worktree "):
            if current is not None:
                entries.append(current)
            current = RawWorktree(path=line[len("worktree ") :])
        elif current is None:
            continue
        elif line.startswith("HEAD "):
            current.head = line[len("HEAD ") :].strip()
        elif line.startswith("branch "):
            current.branch_ref = line[len("branch ") :].strip()
        elif line == "detached":
            current.detached = True
        elif line == "bare":
            current.bare = True
        elif line == "locked":
            current.locked = True
        elif line.startswith("locked "):
            current.locked = True
            current.locked_reason = line[len("locked ") :].strip()
        elif line == "prunable":
            current.prunable = True
        elif line.startswith("prunable "):
            current.prunable = True
            current.prunable_reason = line[len("prunable ") :].strip()

    if current is not None:
        entries.append(current)
    return entries


def _status_counts(wt_path: Path) -> tuple[int, int]:
    res = _run_git(wt_path, ["status", "--porcelain"])
    if res.returncode != 0:
        return 0, 0
    dirty = 0
    untracked = 0
    for line in res.stdout.splitlines():
        if not line:
            continue
        if line.startswith("?? "):
            untracked += 1
        else:
            dirty += 1
    return dirty, untracked


def _ahead_behind(cwd: Path, left_ref: str, right_ref: str) -> tuple[int | None, int | None]:
    """Return (ahead_of_left, behind_left) for right_ref relative to left_ref."""
    _validate_ref(left_ref)
    _validate_ref(right_ref)
    res = _run_git(cwd, ["rev-list", "--left-right", "--count", f"{left_ref}...{right_ref}", "--"])
    if res.returncode != 0:
        return None, None
    parts = res.stdout.strip().split()
    if len(parts) != 2:
        return None, None
    try:
        behind = int(parts[0])
        ahead = int(parts[1])
    except ValueError:
        return None, None
    return ahead, behind


def _upstream_info(wt_path: Path) -> tuple[str | None, int | None, int | None]:
    res = _run_git(wt_path, ["rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{upstream}"])
    if res.returncode != 0:
        return None, None, None
    upstream = res.stdout.strip()
    if not upstream or upstream.startswith("-"):
        return None, None, None
    ahead, behind = _ahead_behind(wt_path, upstream, "HEAD")
    return upstream, ahead, behind


def _is_squash_merged(repo_path: Path, base_ref: str, head_sha: str, base_tree: str | None) -> bool:
    """Return True if merging head_sha into base_ref yields the exact same tree as base_ref."""
    if not base_tree or not head_sha or set(head_sha) == {"0"}:
        return False
    _validate_ref(base_ref)
    _validate_ref(head_sha)
    res = _run_git(repo_path, ["merge-tree", "--write-tree", base_ref, head_sha])
    if res.returncode != 0:
        # Either merge conflict (rc=1) or git version lacks --write-tree (rc=129)
        return False
    first_line = res.stdout.splitlines()[0].strip() if res.stdout.strip() else ""
    return bool(first_line) and first_line == base_tree


def _classify_recommendation(
    *,
    is_main: bool,
    locked: bool = False,
    exists: bool,
    is_dirty: bool,
    ahead_upstream: int | None,
    merged_into_base: bool,
) -> str:
    if is_main:
        return "main-checkout"
    if locked:
        return "keep-locked"
    if not exists:
        return "safe-to-prune-missing"
    if is_dirty:
        return "keep-dirty"
    if ahead_upstream is not None and ahead_upstream > 0:
        return "keep-unpushed"
    if merged_into_base:
        return "safe-to-prune-merged"
    return "keep-active"


def collect_inventory(repo_arg: str, base_arg: str | None = None) -> dict[str, Any]:
    """Collect read-only worktree inventory for the repository."""
    repo_path, common_dir = _resolve_repo_paths(repo_arg)
    base_ref = _detect_base_ref(repo_path, base_arg)

    base_tree: str | None = None
    if base_ref is not None:
        tree_res = _run_git(repo_path, ["rev-parse", f"{base_ref}^{{tree}}"])
        if tree_res.returncode == 0:
            base_tree = tree_res.stdout.strip()

    list_res = _run_git(repo_path, ["worktree", "list", "--porcelain"])
    if list_res.returncode != 0:
        detail = list_res.stderr.strip() or list_res.stdout.strip() or "git worktree list failed"
        raise InventoryError(detail)

    raw_entries = parse_worktree_porcelain(list_res.stdout)
    primary_root = common_dir.parent.resolve()
    records: list[WorktreeRecord] = []

    for idx, raw in enumerate(raw_entries):
        wt_path = Path(raw.path)
        exists = wt_path.is_dir()
        resolved_wt = wt_path.resolve() if exists else wt_path
        is_main = idx == 0 or (not raw.bare and exists and resolved_wt == primary_root)

        branch_name: str | None = None
        if raw.branch_ref.startswith("refs/heads/"):
            branch_name = raw.branch_ref[len("refs/heads/") :]
        elif raw.branch_ref:
            branch_name = raw.branch_ref

        dirty_count = 0
        untracked_count = 0
        upstream: str | None = None
        ahead_upstream: int | None = None
        behind_upstream: int | None = None

        if exists and not raw.bare:
            dirty_count, untracked_count = _status_counts(wt_path)
            if not raw.detached and branch_name:
                upstream, ahead_upstream, behind_upstream = _upstream_info(wt_path)

        is_dirty = (dirty_count + untracked_count) > 0

        ahead_base: int | None = None
        behind_base: int | None = None
        squash_merged = False
        merged_into_base = False

        has_valid_head = bool(raw.head) and set(raw.head) != {"0"} and not raw.head.startswith("-")
        if base_ref is not None and has_valid_head and not raw.bare:
            ahead_base, behind_base = _ahead_behind(repo_path, base_ref, raw.head)
            if ahead_base == 0:
                merged_into_base = True
            elif ahead_base is not None and ahead_base > 0:
                squash_merged = _is_squash_merged(repo_path, base_ref, raw.head, base_tree)
                if squash_merged:
                    merged_into_base = True

        recommendation = _classify_recommendation(
            is_main=is_main,
            locked=raw.locked,
            exists=exists,
            is_dirty=is_dirty,
            ahead_upstream=ahead_upstream,
            merged_into_base=merged_into_base,
        )

        records.append(
            WorktreeRecord(
                path=str(wt_path),
                is_main=is_main,
                exists=exists,
                bare=raw.bare,
                detached=raw.detached,
                branch=branch_name,
                head=raw.head,
                locked=raw.locked,
                prunable=raw.prunable or not exists,
                dirty_count=dirty_count,
                untracked_count=untracked_count,
                is_dirty=is_dirty,
                upstream=upstream,
                ahead_upstream=ahead_upstream,
                behind_upstream=behind_upstream,
                ahead_base=ahead_base,
                behind_base=behind_base,
                merged_into_base=merged_into_base,
                squash_merged=squash_merged,
                recommendation=recommendation,
            )
        )

    summary: dict[str, int] = {}
    for rec in records:
        summary[rec.recommendation] = summary.get(rec.recommendation, 0) + 1

    return {
        "repo": str(repo_path),
        "git_common_dir": str(common_dir),
        "base_ref": base_ref,
        "worktrees": [asdict(r) for r in records],
        "summary": summary,
    }


def _format_table(data: dict[str, Any]) -> str:
    lines: list[str] = [
        f"Repository: {data['repo']}",
        f"Base ref:   {data['base_ref'] or '(none)'}",
        "",
        f"{'RECOMMENDATION':<24} {'BRANCH':<26} {'DIRTY':<8} {'BASE(+/-)':<11} {'PATH'}",
        f"{'-' * 24} {'-' * 26} {'-' * 8} {'-' * 11} {'-' * 40}",
    ]
    for wt in data["worktrees"]:
        branch = wt["branch"] or ("(detached)" if wt["detached"] else "(bare)")
        dirty_str = f"{wt['dirty_count']}m/{wt['untracked_count']}u" if wt["exists"] else "missing"
        if wt["ahead_base"] is not None and wt["behind_base"] is not None:
            base_delta = f"+{wt['ahead_base']}/-{wt['behind_base']}"
            if wt["squash_merged"]:
                base_delta += "(sq)"
        else:
            base_delta = "-"
        lines.append(f"{wt['recommendation']:<24} {branch:<26} {dirty_str:<8} {base_delta:<11} {wt['path']}")
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="worktree-inventory.py",
        description="Read-only Git worktree inventory and pruning-safety classifier.",
    )
    parser.add_argument("--repo", default=".", help="Path to Git repository or worktree (default: .)")
    parser.add_argument(
        "--base",
        default=None,
        help="Base ref to check merge status against (auto-detects origin/main, main, origin/master, master)",
    )
    parser.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON output")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        data = collect_inventory(args.repo, args.base)
    except InventoryError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if args.as_json:
        print(json.dumps(data, indent=2))
    else:
        print(_format_table(data))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
