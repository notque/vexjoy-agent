#!/usr/bin/env python3
"""Grant, revoke or list a hook bypass for the current Claude Code session.

Every blocking hook honors its bypass variable from three sources: the session
env, an inline prefix on a Bash command, and a grant written by this script
(`hooks/lib/bypass.py`). A grant covers only the session that made it
(`CLAUDE_CODE_SESSION_ID`) and expires after `--minutes` (default 10, max 60).

Use a bypass only when the owner says so for the current task
(`/home/feedgen/AGENTS.md`, "Hook Contract"), and report which one you used.

    python3 scripts/hook-bypass.py grant PLAN_GATE_BYPASS [--minutes 10]
    python3 scripts/hook-bypass.py revoke PLAN_GATE_BYPASS
    python3 scripts/hook-bypass.py list
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "hooks" / "lib"))
from bypass import GRANT_MAX_MINUTES, grant_dir, grant_expiry, grant_path, valid_name, valid_session


def _session(args: argparse.Namespace) -> str:
    sid = args.session or os.environ.get("CLAUDE_CODE_SESSION_ID", "")
    if not valid_session(sid):
        sys.exit("hook-bypass: no valid session id (CLAUDE_CODE_SESSION_ID unset); run this from the agent's Bash tool")
    return sid


def _audit(action: str, sid: str, name: str, extra: str = "") -> None:
    line = json.dumps({"ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "action": action, "session": sid, "name": name})
    try:
        log = grant_dir() / "audit.log"
        log.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with log.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
        os.chmod(log, 0o600)
    except OSError:
        pass
    print(f"[hook-bypass] AUDIT {action} {name} session={sid[:8]} {extra}".rstrip(), file=sys.stderr)


def main() -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    ap.add_argument("action", choices=["grant", "revoke", "list"])
    ap.add_argument("name", nargs="?")
    ap.add_argument("--minutes", type=int, default=10)
    ap.add_argument("--session", help="session id (default: CLAUDE_CODE_SESSION_ID)")
    args = ap.parse_args()
    sid = _session(args)

    if args.action == "list":
        d = grant_dir() / sid
        for f in sorted(d.glob("*.json")) if d.is_dir() else []:
            exp = grant_expiry(sid, f.stem)
            if exp:
                print(f"{f.stem}\t{int((exp - time.time()) // 60)} min left")
        return 0

    if not args.name or not valid_name(args.name):
        sys.exit("hook-bypass: name must look like SOME_GATE_BYPASS, *_SKIP or *_DISABLE")
    path = grant_path(sid, args.name)
    if path is None:
        sys.exit("hook-bypass: invalid name or session")

    if args.action == "revoke":
        path.unlink(missing_ok=True)
        _audit("revoke", sid, args.name)
        return 0

    if not 1 <= args.minutes <= GRANT_MAX_MINUTES:
        sys.exit(f"hook-bypass: --minutes must be 1..{GRANT_MAX_MINUTES}")
    grant_dir().mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(grant_dir(), 0o700)
    path.parent.mkdir(exist_ok=True, mode=0o700)
    expires = time.time() + args.minutes * 60
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"expires": expires, "granted": time.time()}), encoding="utf-8")
    os.chmod(tmp, 0o600)
    tmp.replace(path)
    _audit("grant", sid, args.name, f"minutes={args.minutes}")
    print(
        f"{args.name} granted for this session for {args.minutes} min; revoke with: hook-bypass.py revoke {args.name}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
