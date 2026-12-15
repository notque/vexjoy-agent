#!/usr/bin/env python3
"""Receipts CLI: verification evidence on any runtime (hooks/receipts.py does this automatically on Claude Code).

  run -- CMD...       run one check command (argv, no shell), print its output, and record a receipt
  status              per kind: last outcome, and code files changed after the last passing run
  check-text FILE     verification claims and local-path leaks in text you are about to publish
  probe TRANSCRIPT    transcript record types the receipts parser doesn't know (format drift)

Receipts live under ~/.claude/state/receipts/<session>.jsonl. On Claude Code the
hook uses the session id. Elsewhere pass --session, or set VEXJOY_SESSION_ID; the
default is `manual-<repo name>`.

Exit codes: 0 clean, 1 something to look at (status/check-text), the wrapped
command's code for `run`, 2 usage error.
"""

from __future__ import annotations

import argparse
import os
import shlex
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "hooks" / "lib"))
import receipts_lib as rl


def _session(args, root: str | None) -> str:
    if args.session:
        return args.session
    env = os.environ.get("VEXJOY_SESSION_ID")
    if env:
        return env
    return f"manual-{Path(root).name if root else 'none'}"


def cmd_run(args) -> int:
    if not args.command:
        print("receipts: run needs a command after --", file=sys.stderr)
        return 2
    command = shlex.join(args.command)
    try:
        proc = subprocess.run(args.command, capture_output=True, text=True)  # argv, no shell
    except OSError as exc:
        print(f"receipts: can't run {args.command[0]}: {exc}", file=sys.stderr)
        return 127
    sys.stdout.write(proc.stdout)
    sys.stderr.write(proc.stderr)
    parsed = rl.parse_outcomes(command, proc.stdout + "\n" + proc.stderr, proc.returncode == 0)
    root = rl.repo_root(os.getcwd())
    if parsed["kinds"] and root:
        fp = rl.fingerprint(root)
        if fp:
            rl.save_receipt(
                _session(args, root),
                {"ts": round(time.time(), 3), "cmd": command[:120], "kinds": parsed["kinds"], "fp": fp},
            )
            print(f"[receipts] recorded {parsed['kinds']}", file=sys.stderr)
    elif parsed["families"]:
        print(f"[receipts] not recorded: {parsed['not_statable']}", file=sys.stderr)
    return proc.returncode


def cmd_status(args) -> int:
    root = rl.repo_root(os.getcwd())
    if not root:
        print("receipts: not in a git repo", file=sys.stderr)
        return 2
    receipts = rl.load_receipts(_session(args, root), root)
    if not receipts:
        print("no receipts for this session and repo")
        return 0
    flagged = 0
    for kind, row in sorted(rl.unverified(receipts, root).items()):
        if row.get("no_pass") or row["last_outcome"] == "failed":
            print(f"{kind}: last run failed: {row['last_cmd']}")
            flagged += 1
        elif row["changed"]:
            print(f"{kind}: {len(row['changed'])} code file(s) changed after the last pass ({row['last_cmd']}):")
            for p in row["changed"]:
                print(f"  {p}")
            flagged += 1
        else:
            print(f"{kind}: verified, no code changed after the last pass ({row['last_cmd']})")
    return 1 if flagged else 0


def cmd_check_text(args) -> int:
    text = Path(args.file).read_text(encoding="utf-8", errors="replace")
    root = rl.repo_root(os.getcwd())
    receipts = rl.load_receipts(_session(args, root), root) if root else []
    flagged = 0
    for f in rl.check_claims(text, receipts, root or "") if root else []:
        extra = f" ({', '.join(f.get('changed', [])[:5])})" if f["state"] == "stale" else ""
        print(f'{f["state"]}: {f["kind"]}: "{f["quote"]}"{extra}')
        flagged += f["state"] in ("contradicted", "stale")
    for leak in rl.path_leaks(text):
        print(f"leak: {leak}")
        flagged += 1
    return 1 if flagged else 0


def cmd_probe(args) -> int:
    rows = rl.read_tail(args.transcript, max_bytes=args.max_bytes)
    unknown = rl.unknown_record_types(rows)
    print(f"records read: {len(rows)}")
    for t, n in sorted(unknown.items(), key=lambda kv: -kv[1]):
        print(f"unknown type: {t} ({n})")
    return 1 if unknown and args.strict else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--session", help="receipt session id (default: $VEXJOY_SESSION_ID or manual-<repo>)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("run")
    p.add_argument("command", nargs=argparse.REMAINDER)
    sub.add_parser("status")
    p = sub.add_parser("check-text")
    p.add_argument("file")
    p = sub.add_parser("probe")
    p.add_argument("transcript")
    p.add_argument("--max-bytes", type=int, default=50_000_000)
    p.add_argument("--strict", action="store_true", help="exit 1 when unknown types are found")
    args = ap.parse_args(argv)
    if args.cmd == "run" and args.command and args.command[0] == "--":
        args.command = args.command[1:]
    return {"run": cmd_run, "status": cmd_status, "check-text": cmd_check_text, "probe": cmd_probe}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
