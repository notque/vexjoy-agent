#!/usr/bin/env python3
"""Scope claim ledger CLI: claim, release, list, check, reconcile, prune.

Workers that run under ``--strict-scope`` or in a fan-out claim the paths and
globs they will edit before editing. Claims live in the git common dir, so all
worktrees of one repository share them. A claim goes stale when its TTL ends
or its ``--pid`` dies; every command prunes stale claims first.

Usage:
    python3 scripts/scope-claims.py claim [--holder NAME] [--ttl-minutes N] [--pid PID] [--enforce] PATH_OR_GLOB...
    python3 scripts/scope-claims.py release [--holder NAME | --claim-id ID]
    python3 scripts/scope-claims.py list [--json]
    python3 scripts/scope-claims.py check [--holder NAME] PATH...
    python3 scripts/scope-claims.py reconcile [--holder NAME] [--strict] [--json]
    python3 scripts/scope-claims.py prune

``--holder`` defaults to ``$VEXJOY_SCOPE_HOLDER``, then the current branch.
``--repo DIR`` (before the subcommand) picks the checkout; default is cwd.

Exit codes:
    0 = ok (advisory findings still exit 0)
    1 = claim collision; ``check`` found paths claimed by another holder;
        ``reconcile --strict`` found out-of-scope or claimed-by-other changes
    2 = input error (not a git checkout, bad pattern, lock timeout)

Telemetry: every claim, release, collision, prune, and reconcile appends one
JSON line to ``<git-common-dir>/vexjoy-scope-claims/events.jsonl``.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "hooks" / "lib"))

import scope_claims_lib as lib


def _err(message: str) -> int:
    print(f"scope-claims: {message}", file=sys.stderr)
    return 2


def _current_branch(toplevel: Path) -> str | None:
    try:
        proc = subprocess.run(
            ["git", "-C", str(toplevel), "symbolic-ref", "--quiet", "--short", "HEAD"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    branch = proc.stdout.strip()
    return branch or None


def _resolve_holder(explicit: str | None, toplevel: Path) -> str:
    holder = explicit or os.environ.get("VEXJOY_SCOPE_HOLDER") or _current_branch(toplevel)
    return holder or f"worktree:{toplevel.name}"


def _layout(repo: str) -> tuple[Path, Path]:
    layout = lib.find_git_layout(repo)
    if layout is None:
        raise lib.ClaimError(f"not inside a git checkout: {repo}")
    return layout


def _print_claim_line(claim: dict, now: float) -> None:
    remaining = max(0, int(float(claim.get("expires_at", now)) - now))
    pid = claim.get("pid") or "-"
    flags = " enforce" if claim.get("enforce") else ""
    print(
        f"{claim.get('claim_id')}  holder={claim.get('holder')}  ttl_left={remaining}s  pid={pid}{flags}\n"
        f"    worktree={claim.get('worktree')}\n"
        f"    paths={' '.join(claim.get('paths', []))}"
    )


def _public(claim: dict) -> dict:
    return {k: v for k, v in claim.items() if not k.startswith("_")}


def cmd_claim(args: argparse.Namespace, toplevel: Path, common: Path) -> int:
    holder = _resolve_holder(args.holder, toplevel)
    changed = lib.git_changed_files(toplevel, timeout_s=10.0) or []
    baseline = lib.file_mtimes(toplevel, changed)
    result = lib.make_claim(
        common,
        toplevel,
        holder,
        args.paths,
        ttl_s=int(args.ttl_minutes * 60),
        pid=args.pid,
        enforce=args.enforce,
        note=args.note or "",
        baseline=baseline,
        allow_overlap=args.allow_overlap,
    )
    if args.json:
        payload = {**result, "claim": _public(result["claim"]) if result["claim"] else None}
        print(json.dumps(payload, indent=2, sort_keys=True))
    else:
        for item in result["pruned"]:
            print(f"pruned stale claim {item['claim_id']} holder={item['holder']} reason={item['reason']}")
        for conflict in result["conflicts"]:
            pairs = ", ".join(f"{p['pattern']} ~ {p['claimed']}" for p in conflict["overlaps"])
            print(
                f"collision: holder={conflict['holder']} claim={conflict['claim_id']} "
                f"worktree={conflict['worktree']}: {pairs}",
                file=sys.stderr,
            )
        if result["ok"]:
            claim = result["claim"]
            print(f"claimed {claim['claim_id']} holder={claim['holder']} paths={' '.join(claim['paths'])}")
            if not claim.get("pid"):
                print("note: no --pid recorded; the claim ends at its TTL or on release")
        else:
            print(
                "claim refused: another holder holds an overlapping claim. Coordinate, narrow the paths, "
                "or pass --allow-overlap to record the shared scope.",
                file=sys.stderr,
            )
    return 0 if result["ok"] else 1


def cmd_release(args: argparse.Namespace, toplevel: Path, common: Path) -> int:
    holder = None if args.claim_id else _resolve_holder(args.holder, toplevel)
    released = lib.release_claims(common, holder=holder, claim_id=args.claim_id, worktree=toplevel)
    if args.json:
        print(json.dumps({"released": released}))
    else:
        print(f"released {len(released)} claim(s)" + (f": {' '.join(released)}" if released else ""))
    return 0


def cmd_list(args: argparse.Namespace, toplevel: Path, common: Path) -> int:
    now = time.time()
    claims, pruned = lib.list_claims(common, now)
    if args.json:
        print(json.dumps({"claims": [_public(c) for c in claims], "pruned": pruned}, indent=2, sort_keys=True))
        return 0
    for item in pruned:
        print(f"pruned stale claim {item['claim_id']} holder={item['holder']} reason={item['reason']}")
    if not claims:
        print("no active claims")
    for claim in claims:
        _print_claim_line(claim, now)
    return 0


def cmd_check(args: argparse.Namespace, toplevel: Path, common: Path) -> int:
    holder = _resolve_holder(args.holder, toplevel)
    hits = lib.check_paths(common, toplevel, args.paths, holder)
    if args.json:
        print(json.dumps({"holder": holder, "claimed_by_other": hits}, indent=2, sort_keys=True))
    else:
        for hit in hits:
            print(f"claimed: {hit['path']} by holder={hit['holder']} ({hit['pattern']}) worktree={hit['worktree']}")
        if not hits:
            print("free: no other holder claims these paths")
    lib.append_event(lib.ledger_dir(common), {"event": "check", "holder": holder, "hit_count": len(hits)})
    return 1 if hits else 0


def cmd_reconcile(args: argparse.Namespace, toplevel: Path, common: Path) -> int:
    started = time.monotonic()
    ledger = lib.ledger_dir(common)
    claims = lib.active_claims(ledger)
    own, other = lib.split_claims_for_worktree(claims, toplevel)
    if args.holder:
        own = [c for c in own if c.get("holder") == args.holder]
    if not own:
        msg = "no active claims for this worktree; nothing to reconcile"
        print(json.dumps({"status": "no-claims"}) if args.json else msg)
        return 0
    changed_paths = lib.git_changed_files(toplevel, timeout_s=10.0)
    if changed_paths is None:
        return _err("git status failed; reconcile skipped")
    result = lib.reconcile(toplevel, own, other, lib.file_mtimes(toplevel, changed_paths))
    elapsed_ms = round((time.monotonic() - started) * 1000, 1)
    lib.append_event(
        ledger,
        {
            "event": "reconcile",
            "source": "cli",
            "out_of_scope_count": len(result["out_of_scope"]),
            "claimed_by_other_count": len(result["claimed_by_other"]),
            "elapsed_ms": elapsed_ms,
        },
    )
    if args.json:
        print(json.dumps({"status": "ok", **result, "elapsed_ms": elapsed_ms}, indent=2, sort_keys=True))
    else:
        for path in result["out_of_scope"]:
            print(f"out-of-scope: {path}")
        for hit in result["claimed_by_other"]:
            print(f"claimed-by-other: {hit['path']} holder={hit['holder']}")
        if not result["out_of_scope"] and not result["claimed_by_other"]:
            print(f"in scope: every changed file matches {' '.join(result['own_patterns'])}")
    violated = bool(result["out_of_scope"] or result["claimed_by_other"])
    return 1 if violated and args.strict else 0


def cmd_prune(args: argparse.Namespace, toplevel: Path, common: Path) -> int:
    _claims, pruned = lib.list_claims(common)
    if args.json:
        print(json.dumps({"pruned": pruned}))
    else:
        for item in pruned:
            print(f"pruned stale claim {item['claim_id']} holder={item['holder']} reason={item['reason']}")
        print(f"pruned {len(pruned)} stale claim(s)")
    return 0


def _positive_float(text: str) -> float:
    value = float(text)
    if value <= 0:
        raise argparse.ArgumentTypeError("must be > 0")
    return value


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Shared scope claim ledger for worktrees and fan-out workers.")
    parser.add_argument("--repo", default=".", help="checkout to operate on (default: cwd)")
    sub = parser.add_subparsers(dest="command", required=True)

    def add(name: str, help_text: str) -> argparse.ArgumentParser:
        p = sub.add_parser(name, help=help_text)
        p.add_argument("--json", action="store_true", help="machine-readable output")
        return p

    claim = add("claim", "claim paths or globs before editing")
    claim.add_argument("--holder", help="claim holder (default: $VEXJOY_SCOPE_HOLDER, then branch)")
    claim.add_argument("--ttl-minutes", type=_positive_float, default=lib.DEFAULT_TTL_S / 60, help="default 120")
    claim.add_argument("--pid", type=int, help="process whose exit ends the claim (for example $PPID)")
    claim.add_argument("--enforce", action="store_true", help="post-Bash check emits a block decision")
    claim.add_argument("--allow-overlap", action="store_true", help="record the claim despite a collision")
    claim.add_argument("--note", help="short free-text purpose")
    claim.add_argument("paths", nargs="+", help="repo-relative paths or globs")

    release = add("release", "release this holder's claims in this worktree")
    release.add_argument("--holder")
    release.add_argument("--claim-id")

    add("list", "list live claims across all worktrees")

    check = add("check", "report paths another holder already claims")
    check.add_argument("--holder")
    check.add_argument("paths", nargs="+")

    reconcile = add("reconcile", "compare changed files with this worktree's claims")
    reconcile.add_argument("--holder", help="limit to one holder's claims")
    reconcile.add_argument("--strict", action="store_true", help="exit 1 on any violation")

    add("prune", "delete stale claims")
    return parser


COMMANDS = {
    "claim": cmd_claim,
    "release": cmd_release,
    "list": cmd_list,
    "check": cmd_check,
    "reconcile": cmd_reconcile,
    "prune": cmd_prune,
}


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        toplevel, common = _layout(args.repo)
        if args.command == "claim" and args.ttl_minutes * 60 > lib.MAX_TTL_S:
            raise lib.ClaimError(f"--ttl-minutes may not exceed {lib.MAX_TTL_S // 60}")
        return COMMANDS[args.command](args, toplevel, common)
    except lib.ClaimError as exc:
        return _err(str(exc))
    except TimeoutError as exc:
        return _err(str(exc))


if __name__ == "__main__":
    sys.exit(main())
