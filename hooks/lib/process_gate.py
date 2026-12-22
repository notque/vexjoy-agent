"""Shared mode for the gates that enforce a working method rather than safety.

The plan, dispatch-spec, and synthesis gates advise by default: the call goes
through and the model reads the reason once per session. ``VEXJOY_PROCESS_GATES=deny``
makes them block. Safety gates never read this variable.
"""

from __future__ import annotations

import hashlib
import os
import re
import sys
import time
from pathlib import Path

MODE_ENV = "VEXJOY_PROCESS_GATES"
_KEEP_SECONDS = 2 * 86400


def blocks() -> bool:
    """True when the user asked for process gates to block."""
    return os.environ.get(MODE_ENV, "").strip().lower() == "deny"


def first_time(hook: str, reason: str, event: dict | None) -> bool:
    """True the first time this session gets this advice. A state error counts as the first time."""
    from hook_utils import get_session_id

    folder = Path.home() / ".claude" / "state" / "process-gates"
    # Numbers such as a plan's age change between calls; the advice does not.
    rule = re.sub(r"\d+", "#", reason)
    key = hashlib.sha256(f"{get_session_id(event)}\0{hook}\0{rule}".encode()).hexdigest()[:32]
    try:
        folder.mkdir(parents=True, exist_ok=True)
        for old in folder.iterdir():
            if time.time() - old.stat().st_mtime > _KEEP_SECONDS:
                old.unlink(missing_ok=True)
        if (folder / key).exists():
            return False
        (folder / key).touch()
    except OSError as exc:
        print(f"[{hook}] cannot record the advice: {exc}", file=sys.stderr)
    return True


def advise(hook: str, reason: str, event: dict | None) -> None:
    """Let the call through and show the model the reason, once per session."""
    from hook_utils import context_output, empty_output

    if first_time(hook, reason, event):
        context_output("PreToolUse", f"[{hook}] Advice, not a block: {reason}").print_and_exit()
    empty_output("PreToolUse").print_and_exit()
