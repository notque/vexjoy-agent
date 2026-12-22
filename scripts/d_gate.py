"""/d's one rule as code: the intent receipt.

`/d` is an intent check, then `/do`. `jev-intent-align.py` writes a receipt for
every check (also on `unavailable` and `error`, so a decisions outage never
blocks). `build-dispatch.py` with `"router": "d"` refuses to run without a
receipt whose request hash and intent hash match `task_spec.request_verbatim`
and `task_spec.intent`, and prints the command to run. Everything after the
receipt is `/do`: same rules, same graph run, same output.

This is a check the model can skip by not calling the script, so it is a
tool-enforced gate, not a hook boundary. Receipts hold hashes and verdicts only,
never request or intent text. Stdlib only; never raises from `write_receipt`.
"""

from __future__ import annotations

import hashlib
import json
import os
import posixpath
import re
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

RECEIPT_DIR_ENV = "VEXJOY_D_RECEIPT_DIR"
RECEIPT_MAX_AGE_S = 6 * 3600
# Session id resolution shared by the writer (jev_intent_align) and the reader
# (build-dispatch), so both sides key the same directory.
_SESSION_ENVS = (
    "JEV_SESSION_ID",
    "CLAUDE_CODE_SESSION_ID",
    "CLAUDE_SESSION_ID",
    "ANTIGRAVITY_CONVERSATION_ID",
    "ANTIGRAVITY_SESSION_ID",
)

ROUTER_DO = "do"
ROUTER_D = "d"
VALID_ROUTERS = (ROUTER_DO, ROUTER_D)

ALIGN_HINT = (
    'python3 "$SDIR/jev-intent-align.py" --request-file "$REQUEST_FILE" '
    '--proposed-intent-file "$INTENT_FILE" --json-compact'
)


def resolve_router(decision: dict) -> str:
    """`do` (default, absent) or `d`. Anything else is an input error the caller raises."""
    raw = decision.get("router")
    router = str(raw).strip().lower() if raw not in (None, "") else ROUTER_DO
    if router not in VALID_ROUTERS:
        raise ValueError(f"'router' {raw!r} — must be one of {'/'.join(VALID_ROUTERS)}")
    return router


def session_id() -> str:
    for name in _SESSION_ENVS:
        value = os.environ.get(name, "").strip()
        if value:
            return value
    return "no-session"


def text_hash(value: str | None) -> str:
    """Hash of the text with surrounding whitespace removed (a file and a JSON string differ by a newline)."""
    return hashlib.sha256((value or "").strip().encode("utf-8")).hexdigest()[:16]


def _user_tag() -> str:
    getuid = getattr(os, "getuid", None)
    if callable(getuid):
        return str(getuid())
    raw = os.environ.get("USERNAME") or os.environ.get("USER") or "user"
    return re.sub(r"[^A-Za-z0-9_.-]", "_", raw)[:40] or "user"


def receipt_dir() -> Path:
    override = os.environ.get(RECEIPT_DIR_ENV)
    base = Path(override) if override else Path(tempfile.gettempdir()) / f"vexjoy-d-receipts-{_user_tag()}"
    return base / re.sub(r"[^A-Za-z0-9_.-]", "_", session_id())[:80]


def receipt_path(request: str) -> Path:
    return receipt_dir() / f"{text_hash(request)}.json"


def write_receipt(request: str, intent: str, result: dict[str, Any], phase: str) -> Path | None:
    """Persist one receipt (hashes and verdict only, mode 0600). Returns the path, or None on any failure."""
    try:
        path = receipt_path(request)
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        issues = result.get("issues") if isinstance(result.get("issues"), list) else []
        body = {
            "request_hash": text_hash(request),
            "intent_hash": text_hash(intent),
            "phase": phase,
            "alignment": str(result.get("alignment") or "error"),
            "clarification_needed": bool(result.get("clarification_needed")),
            "issues": [str(i)[:200] for i in issues][:10],
            "questions_version": result.get("questions_version"),
            "ts": time.time(),
        }
        try:
            from scripts.lib.atomic_io import atomic_write_text
        except ImportError:
            _script_dir = str(Path(__file__).resolve().parent)
            if _script_dir not in sys.path:
                sys.path.insert(0, _script_dir)
            from lib.atomic_io import atomic_write_text

        atomic_write_text(path, json.dumps(body), mode=0o600)
        return path
    except Exception:
        return None


def _rerun(why: str) -> str:
    return (
        f"{why} Run the intent check on the exact restated intent, then rerun this command "
        f"with task_spec.intent set to that same text:\n  {ALIGN_HINT}"
    )


def check_receipt(task_spec: dict, now: float | None = None) -> str | None:
    """Return None when a matching receipt allows execution, else the instruction to act on."""
    request = task_spec.get("request_verbatim") if isinstance(task_spec, dict) else None
    intent = task_spec.get("intent") if isinstance(task_spec, dict) else None
    if not isinstance(request, str) or not request.strip():
        return "/d needs task_spec.request_verbatim: the user's message, unchanged."
    if not isinstance(intent, str) or not intent.strip():
        return "/d needs task_spec.intent: the exact restated intent that was checked."
    path = receipt_path(request)
    try:
        receipt = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return _rerun(
            "No intent receipt exists for this request in this session. task_spec.request_verbatim must be the "
            "same text as the validator's request file (the user's message, no /d prefix)."
        )
    if not isinstance(receipt, dict):
        return _rerun("The intent receipt is unreadable.")
    try:
        ts = float(receipt.get("ts") or 0)
    except (TypeError, ValueError):
        return _rerun("The intent receipt is unreadable.")
    age = (now if now is not None else time.time()) - ts
    if age > RECEIPT_MAX_AGE_S:
        return _rerun("The intent receipt is older than 6 hours.")
    if receipt.get("phase") != "proposed":
        return _rerun("The receipt came from a run without --proposed-intent-file.")
    if receipt.get("intent_hash") != text_hash(intent):
        return _rerun("The receipt was issued for a different intent than task_spec.intent.")
    alignment = receipt.get("alignment")
    if receipt.get("clarification_needed"):
        # The check sets this only when the intent itself matches, so the user's answer settles the review.
        if str(task_spec.get("clarification") or "").strip():
            return None
        return (
            "Jev flagged an essential ambiguity. Ask the user one concise question and stop. After the answer, "
            "put it in task_spec.clarification (or restate the intent and rerun the validator)."
        )
    if alignment == "review" and not str(task_spec.get("gaps") or "").strip():
        issues = "; ".join(receipt.get("issues") or []) or "unspecified"
        return (
            f"Intent alignment returned review ({issues}). Correct the restated intent and rerun the "
            "check once; if issues remain, carry them into task_spec.gaps and rerun this command."
        )
    return None
