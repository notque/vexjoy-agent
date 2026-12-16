#!/usr/bin/env python3
# hook-version: 1.0.0
"""
UserPromptSubmit hook -- shadow-first every-turn Jev model-routing classifier.

Runs ``scripts/jev_model_routing.py`` on each human turn, tracks redacted
per-session turn history for mid-thread shift detection, appends
privacy-bounded JSONL telemetry to ``<CLAUDE_LEARNING_DIR>/model-routing-signals.jsonl``,
and optionally injects a compact ``[jev-model-routing]`` summary when
``VEXJOY_MODEL_ROUTING_MODE=inject``.

Modes (``VEXJOY_MODEL_ROUTING_MODE``, default ``off``):
  - ``observe``: classify, update session state, log telemetry, emit empty output.
    Each turn spends one decisions call; only ``scripts/router-metrics.py`` reads
    the log, so turn it on only while collecting routing data.
  - ``inject``:  same as ``observe``, plus inject compact context when status == "ok".
  - ``off``:     exit 0 silently without classifying or writing state (default).

Fail-open in every error path: never blocks a prompt and always exits 0.
"""

import sys  # vexjoy-pyguard

if sys.version_info < (3, 10):  # vexjoy-pyguard advisory
    import os

    if not os.environ.get("VEXJOY_PYGUARD_REEXEC"):
        os.environ["VEXJOY_PYGUARD_REEXEC"] = "1"
        for _d in [*os.environ.get("PATH", "").split(os.pathsep), "/opt/homebrew/bin", "/usr/local/bin", "/usr/bin"]:
            for _v in ("14", "13", "12", "11", "10"):
                _p = os.path.join(_d, "python3." + _v)
                if _d and "/shims" not in _d and os.access(_p, os.X_OK):
                    os.execv(_p, [_p, *sys.argv])
    sys.stderr.write(
        "[vexjoy] hook %s needs Python 3.10+, got %s (%s); run ./install.sh in vexjoy-agent from a terminal"
        " outside Claude Code (gated tool calls stay blocked until then)\n"
        % (__file__.rsplit("/", 1)[-1], sys.version.split()[0], sys.executable)
    )
    sys.exit(0)

import hashlib
import json
import os
import re
import subprocess
import tempfile
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_HOOKS_DIR = Path(__file__).resolve().parent
_HOOKS_LIB = _HOOKS_DIR / "lib"
_SCRIPTS_CANDIDATES = (
    _HOOKS_DIR.parent / "scripts",
    Path.home() / ".claude" / "scripts",
    Path.home() / ".gemini" / "scripts",
)
if str(_HOOKS_LIB) not in sys.path:
    sys.path.insert(0, str(_HOOKS_LIB))
for _candidate in _SCRIPTS_CANDIDATES:
    if _candidate.is_dir() and str(_candidate) not in sys.path:
        sys.path.insert(0, str(_candidate))

from atomic_io import atomic_write_text
from hook_utils import (
    context_output,
    empty_output,
    ensure_owner_only_dir,
    ensure_owner_only_file,
    hook_error,
    open_owner_only_append,
)
from secret_redact import redact_text
from stdin_timeout import read_stdin

if sys.platform == "win32":
    import msvcrt

    _LOCK_WAIT_SEC = 1.0
    _LOCK_POLL_SEC = 0.01

    def _acquire_lock(fd: int) -> None:
        deadline = time.monotonic() + _LOCK_WAIT_SEC
        while True:
            try:
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                return
            except OSError:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(_LOCK_POLL_SEC)

    def _release_lock(fd: int) -> None:
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)

else:
    import fcntl

    def _acquire_lock(fd: int) -> None:
        fcntl.flock(fd, fcntl.LOCK_EX)

    def _release_lock(fd: int) -> None:
        fcntl.flock(fd, fcntl.LOCK_UN)


HOOK_NAME = "jev-model-route-userprompt"
EVENT_NAME = "UserPromptSubmit"
_BYPASS_ENV = "JEV_MODEL_ROUTE_USERPROMPT_BYPASS"
_INJECTOR_BYPASS_ENV = "JEV_ROUTE_INJECTOR_USERPROMPT_BYPASS"
_MODE_ENV = "VEXJOY_MODEL_ROUTING_MODE"
_SYNC_ENV = "VEXJOY_MODEL_ROUTING_SYNC"
_STATE_DIR_ENV = "VEXJOY_MODEL_ROUTING_STATE_DIR"
_DEFAULT_STATE_DIR = "/tmp/vexjoy-model-routing-state"
_VALID_MODES = frozenset({"observe", "inject", "off"})

# Mirrors hooks/jev-route-injector-userprompt.py DETECT_PATTERN.
_D_INVOCATION_RE = re.compile(r"^\s*/d\b\s*", re.IGNORECASE)

# Antigravity / harness non-human wakeup prefixes and trigger markers.
_NON_HUMAN_WAKEUP_PREFIXES: tuple[str, ...] = (
    "[message]",
    "[task",
    "<system_message>",
    "<system-message>",
)
_NON_HUMAN_WAKEUP_TRIGGERS: frozenset[str] = frozenset(
    {"wakeup", "message", "subagent_reply", "background_task", "timer", "cron"}
)

CLASSIFY_TIMEOUT_SECONDS = 4.0
STDIN_TIMEOUT_SECONDS = 3
MAX_STORED_MESSAGE_CHARS = 4000


def _request_hash(prompt: str) -> str:
    """Return the first 16 hex chars of SHA-256 of ``prompt`` (matches jev_model_routing._text_hash)."""
    return hashlib.sha256(prompt.encode("utf-8", errors="replace")).hexdigest()[:16]


def is_non_human_wakeup(prompt: str, event: dict[str, Any] | None = None) -> bool:
    """Return True when the payload represents a machine/Antigravity wakeup rather than a human turn."""
    if isinstance(event, dict):
        if event.get("is_wakeup") is True or event.get("wakeup") is True:
            return True
        trigger = event.get("trigger") or event.get("invocation_reason") or event.get("invocationReason")
        if isinstance(trigger, str) and trigger.strip().lower() in _NON_HUMAN_WAKEUP_TRIGGERS:
            return True
    if not isinstance(prompt, str):
        return False
    lowered = prompt.strip().lower()
    return any(lowered.startswith(prefix) for prefix in _NON_HUMAN_WAKEUP_PREFIXES)


def is_d_invocation(prompt: str) -> bool:
    """Return True when ``prompt`` starts with a ``/d`` router invocation."""
    return isinstance(prompt, str) and bool(_D_INVOCATION_RE.match(prompt))


def _is_jev_available() -> bool:
    """Return True when a Jev transport key is configured."""
    try:
        import jev_transport

        avail, _ = jev_transport.available()
        return bool(avail)
    except Exception:
        return False


def get_mode() -> str:
    """Return normalized routing mode (observe|inject|off), defaulting to off."""
    raw = os.environ.get(_MODE_ENV, "off").strip().lower()
    return raw if raw in _VALID_MODES else "off"


def detect_provider() -> str:
    """Infer target provider lane from hook runtime environment."""
    if (
        os.environ.get("VEXJOY_HOOK_RUNTIME", "").strip().lower() == "antigravity"
        or os.environ.get("ANTIGRAVITY_AGENT") == "1"
        or bool(os.environ.get("ANTIGRAVITY_SESSION_ID"))
        or bool(os.environ.get("AGY_SESSION_ID"))
    ):
        return "antigravity"
    if os.environ.get("CODEX_SESSION_ID") or os.environ.get("CODEX_THREAD_ID"):
        return "openai"
    return "anthropic"


def extract_prompt(event: dict[str, Any]) -> str:
    """Extract raw user prompt text defensively across hook payload schemas."""
    if not isinstance(event, dict):
        return ""
    for key in ("prompt", "message", "userMessage"):
        value = event.get(key)
        if isinstance(value, str) and value:
            return value
    tool_input = event.get("tool_input")
    if isinstance(tool_input, dict):
        value = tool_input.get("prompt")
        if isinstance(value, str):
            return value
    return ""


def _state_dir() -> Path:
    override = os.environ.get(_STATE_DIR_ENV, "").strip()
    return Path(override) if override else Path(_DEFAULT_STATE_DIR)


def _safe_session_id(session_id: str | None) -> str:
    sid = session_id.strip() if isinstance(session_id, str) and session_id.strip() else "nosession"
    return "".join(c if c.isalnum() or c in "-_" else "_" for c in sid)[:64] or "nosession"


def state_file_path(session_id: str | None) -> Path:
    return _state_dir() / f"turn-state-{_safe_session_id(session_id)}.json"


def _lock_file_path(path: Path) -> Path:
    return path.with_suffix(path.suffix + ".lock")


@contextmanager
def _state_lock(path: Path):
    """Hold an exclusive advisory lock on a sidecar 0600 file across state I/O."""
    lock_fd: int | None = None
    try:
        ensure_owner_only_dir(path.parent)
        lock_path = _lock_file_path(path)
        lock_fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o600)
        try:
            os.fchmod(lock_fd, 0o600)
        except (AttributeError, OSError):
            pass
        _acquire_lock(lock_fd)
    except OSError:
        if lock_fd is not None:
            try:
                os.close(lock_fd)
            except OSError:
                pass
            lock_fd = None
    try:
        yield
    finally:
        if lock_fd is not None:
            try:
                _release_lock(lock_fd)
            except OSError:
                pass
            try:
                os.close(lock_fd)
            except OSError:
                pass


def _load_state_unlocked(path: Path) -> dict[str, Any]:
    try:
        if path.is_file():
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
    except (OSError, json.JSONDecodeError, ValueError):
        pass
    return {
        "turn_index": 0,
        "last_human_message": None,
        "previous_human_message": None,
        "last_request_hash": None,
        "last_routing": None,
    }


def load_turn_state(session_id: str | None) -> dict[str, Any]:
    """Read prior turn state for ``session_id`` under the sidecar flock."""
    path = state_file_path(session_id)
    with _state_lock(path):
        return _load_state_unlocked(path)


def _bound_redacted_message(prompt: str) -> str:
    """Redact secrets FIRST, then tail-bound to MAX_STORED_MESSAGE_CHARS."""
    redacted = redact_text(prompt).strip()
    if len(redacted) <= MAX_STORED_MESSAGE_CHARS:
        return redacted
    omitted = len(redacted) - MAX_STORED_MESSAGE_CHARS
    notice = f"[{omitted} chars omitted]\n"
    budget = MAX_STORED_MESSAGE_CHARS - len(notice)
    if budget < 20:
        return redacted[-MAX_STORED_MESSAGE_CHARS:]
    return notice + redacted[-budget:]


def _compact_routing_summary(result: dict[str, Any]) -> dict[str, Any] | None:
    if result.get("status") != "ok":
        return None
    tt = result.get("task_type") if isinstance(result.get("task_type"), dict) else {}
    oe = result.get("open_endedness") if isinstance(result.get("open_endedness"), dict) else {}
    rec = result.get("recommendation") if isinstance(result.get("recommendation"), dict) else {}
    summary = {
        "task_type": tt.get("choice"),
        "open_endedness_label": oe.get("label"),
        "recommended_policy": rec.get("recommended_policy"),
    }
    return {k: v for k, v in summary.items() if isinstance(v, str) and v} or None


def _claim_turn_state(
    session_id: str | None,
    prompt: str,
    request_hash: str,
) -> tuple[int, str | None, dict[str, Any] | None] | None:
    """Atomically check for duplicate ``request_hash`` and advance turn state under flock.

    Returns ``None`` when ``request_hash`` matches ``last_request_hash``
    (e.g. Antigravity wakeup re-delivering the previous prompt), leaving state
    untouched. Otherwise persists the advanced state (0600) and returns
    ``(next_turn_index, previous_message, previous_routing)``.
    """
    path = state_file_path(session_id)
    redacted_msg = _bound_redacted_message(prompt)
    with _state_lock(path):
        ensure_owner_only_dir(path.parent)
        current = _load_state_unlocked(path)
        if current.get("last_request_hash") == request_hash:
            return None
        previous_message = (
            current.get("last_human_message") if isinstance(current.get("last_human_message"), str) else None
        )
        previous_routing = current.get("last_routing") if isinstance(current.get("last_routing"), dict) else None
        prev_idx = current.get("turn_index", 0)
        next_idx = (prev_idx if isinstance(prev_idx, int) and not isinstance(prev_idx, bool) else 0) + 1
        updated = {
            "turn_index": next_idx,
            "last_human_message": redacted_msg,
            "previous_human_message": previous_message,
            "last_request_hash": request_hash,
            "last_routing": None,
            "updated_at": datetime.now(tz=timezone.utc).isoformat(),
        }
        atomic_write_text(path, json.dumps(updated, separators=(",", ":")), mode=0o600)
        ensure_owner_only_file(path)
        return next_idx, previous_message, previous_routing


def update_last_routing(
    session_id: str | None,
    *,
    turn_index: int,
    routing_summary: dict[str, Any] | None,
) -> bool:
    """Update ``last_routing`` in state file only when ``turn_index`` still matches."""
    path = state_file_path(session_id)
    with _state_lock(path):
        current = _load_state_unlocked(path)
        if current.get("turn_index") != turn_index:
            return False
        current["last_routing"] = routing_summary
        current["updated_at"] = datetime.now(tz=timezone.utc).isoformat()
        ensure_owner_only_dir(path.parent)
        atomic_write_text(path, json.dumps(current, separators=(",", ":")), mode=0o600)
        ensure_owner_only_file(path)
        return True


def save_turn_state(
    session_id: str | None,
    prompt: str,
    result: dict[str, Any],
    *,
    request_hash: str | None = None,
) -> int:
    """Atomically advance turn_index and persist redacted last_human_message (0600)."""
    path = state_file_path(session_id)
    redacted_msg = _bound_redacted_message(prompt)
    routing_summary = _compact_routing_summary(result)
    req_hash = request_hash or _request_hash(prompt)
    with _state_lock(path):
        ensure_owner_only_dir(path.parent)
        current = _load_state_unlocked(path)
        previous_message = (
            current.get("last_human_message") if isinstance(current.get("last_human_message"), str) else None
        )
        prev_idx = current.get("turn_index", 0)
        next_idx = (prev_idx if isinstance(prev_idx, int) and not isinstance(prev_idx, bool) else 0) + 1
        updated = {
            "turn_index": next_idx,
            "last_human_message": redacted_msg,
            "previous_human_message": previous_message,
            "last_request_hash": req_hash,
            "last_routing": routing_summary,
            "updated_at": datetime.now(tz=timezone.utc).isoformat(),
        }
        atomic_write_text(path, json.dumps(updated, separators=(",", ":")), mode=0o600)
        ensure_owner_only_file(path)
        return next_idx


def _learning_dir() -> Path:
    env_dir = os.environ.get("CLAUDE_LEARNING_DIR", "").strip()
    return Path(env_dir) if env_dir else Path.home() / ".claude" / "learning"


def telemetry_path() -> Path:
    return _learning_dir() / "model-routing-signals.jsonl"


def append_telemetry(result: dict[str, Any], *, mode: str, turn_index: int) -> None:
    """Append one privacy-bounded JSONL signal record (0600, never raw prompts)."""
    try:
        path = telemetry_path()
        ensure_owner_only_dir(path.parent)
        ensure_owner_only_file(path)
        record = {
            "ts": datetime.now(tz=timezone.utc).isoformat(),
            "session_id": result.get("session_id"),
            "turn_index": turn_index,
            "mode": mode,
            "status": result.get("status"),
            "available": result.get("available"),
            "source": result.get("source"),
            "model": result.get("model"),
            "provider": result.get("provider"),
            "questions_version": result.get("questions_version"),
            "request_hash": result.get("request_hash"),
            "prev_request_hash": result.get("prev_request_hash"),
            "task_type": result.get("task_type"),
            "open_endedness": result.get("open_endedness"),
            "task_shift": result.get("task_shift"),
            "recommendation": result.get("recommendation"),
            "latency_ms": result.get("latency_ms"),
            "reason": result.get("reason"),
        }
        with open_owner_only_append(path) as fh:
            fh.write(json.dumps(record, separators=(",", ":")) + "\n")
    except Exception:
        pass


def build_injection(result: dict[str, Any]) -> str:
    """Format compact single-line [jev-model-routing] context for inject mode."""
    tt = result.get("task_type") if isinstance(result.get("task_type"), dict) else {}
    oe = result.get("open_endedness") if isinstance(result.get("open_endedness"), dict) else {}
    ts = result.get("task_shift") if isinstance(result.get("task_shift"), dict) else None
    rec = result.get("recommendation") if isinstance(result.get("recommendation"), dict) else {}

    tt_choice = tt.get("choice", "unknown")
    tt_settled = "true" if tt.get("settled") else "false"
    tt_margin = tt.get("margin")
    margin_str = f"{tt_margin}" if tt_margin is not None else "inf"

    oe_label = oe.get("label", "unknown")
    oe_score = oe.get("score")
    oe_str = f"{oe_label}({oe_score})" if oe_score is not None else str(oe_label)

    if ts is not None:
        ts_str = f"{ts.get('label', 'unknown')}({ts.get('score')})"
    else:
        ts_str = "none"

    policy = rec.get("recommended_policy") or "unknown"
    rec_model = rec.get("recommended_model")
    rec_effort = rec.get("recommended_effort")
    policy_str = f"{policy}({rec_model}/{rec_effort})" if rec_model and rec_effort else str(policy)

    suggest_reroute = "true" if rec.get("suggest_reroute") else "false"
    parts = [
        "[jev-model-routing]",
        f"task_type={tt_choice}(settled={tt_settled},margin={margin_str})",
        f"open_endedness={oe_str}",
        f"task_shift={ts_str}",
        f"recommended_policy={policy_str}",
        f"suggest_reroute={suggest_reroute}",
    ]
    advisory = rec.get("advisory_tier")
    if advisory:
        parts.append(f"advisory_tier={advisory}")
    if rec.get("suggest_reroute") and rec.get("reroute_reason"):
        parts.append(f"reroute_reason={rec['reroute_reason']}")
    return " ".join(parts)


def _spawn_bg_classify(
    *,
    prompt: str,
    previous_message: str | None,
    previous_routing: dict[str, Any] | None,
    cwd: str | None,
    provider: str,
    session_id: str | None,
    turn_index: int,
    mode: str,
) -> bool:
    """Spawn a detached ``--bg-classify`` worker with a private 0600 payload file."""
    payload = {
        "prompt": prompt,
        "previous_message": previous_message,
        "previous_routing": previous_routing,
        "cwd": cwd,
        "provider": provider,
        "session_id": session_id,
        "turn_index": turn_index,
        "mode": mode,
    }
    tmp_path: str | None = None
    try:
        state_dir = _state_dir()
        ensure_owner_only_dir(state_dir)
        fd, tmp_path = tempfile.mkstemp(prefix="bg-classify-", suffix=".json", dir=str(state_dir))
        try:
            os.fchmod(fd, 0o600)
        except (AttributeError, OSError):
            pass
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, separators=(",", ":"))
        ensure_owner_only_file(Path(tmp_path))
        subprocess.Popen(
            [sys.executable, str(Path(__file__).resolve()), "--bg-classify", tmp_path],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            close_fds=True,
        )
        return True
    except Exception:
        if tmp_path:
            try:
                Path(tmp_path).unlink(missing_ok=True)
            except OSError:
                pass
        return False


def _run_bg_classify(payload_path: str) -> None:
    """Run shadow-mode classification out-of-band and clean up the payload file."""
    path = Path(payload_path)
    payload: dict[str, Any] | None = None
    try:
        raw = path.read_text(encoding="utf-8")
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            payload = parsed
    except (OSError, json.JSONDecodeError, ValueError):
        return
    finally:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass

    if not payload or os.environ.get(_BYPASS_ENV) == "1":
        return

    try:
        import jev_model_routing
    except ModuleNotFoundError:
        return

    prompt = payload.get("prompt")
    if not isinstance(prompt, str) or not prompt:
        return
    previous_message = payload.get("previous_message") if isinstance(payload.get("previous_message"), str) else None
    previous_routing = payload.get("previous_routing") if isinstance(payload.get("previous_routing"), dict) else None
    cwd = payload.get("cwd") if isinstance(payload.get("cwd"), str) else None
    provider = payload.get("provider") if isinstance(payload.get("provider"), str) else detect_provider()
    session_id = payload.get("session_id") if isinstance(payload.get("session_id"), str) else None
    raw_idx = payload.get("turn_index")
    turn_index = raw_idx if isinstance(raw_idx, int) and not isinstance(raw_idx, bool) else 1
    mode = payload.get("mode") if isinstance(payload.get("mode"), str) else "observe"

    project = jev_model_routing.detect_project_facts(cwd)
    result = jev_model_routing.classify_turn(
        prompt,
        previous_message=previous_message,
        previous_routing=previous_routing,
        project=project,
        provider=provider,
        timeout=CLASSIFY_TIMEOUT_SECONDS,
        session_id=session_id,
        turn_index=turn_index,
        persist=True,
    )
    append_telemetry(result, mode=mode, turn_index=turn_index)
    routing_summary = _compact_routing_summary(result)
    if routing_summary is not None:
        update_last_routing(session_id, turn_index=turn_index, routing_summary=routing_summary)


def main() -> None:
    if len(sys.argv) >= 3 and sys.argv[1] == "--bg-classify":
        _run_bg_classify(sys.argv[2])
        return

    if os.environ.get(_BYPASS_ENV) == "1":
        if os.environ.get("CLAUDE_HOOKS_DEBUG"):
            print(f"[{HOOK_NAME}] Bypassed via {_BYPASS_ENV}=1", file=sys.stderr)
        sys.exit(0)

    mode = get_mode()
    if mode == "off":
        sys.exit(0)

    raw = read_stdin(timeout=STDIN_TIMEOUT_SECONDS)
    if not raw or not raw.strip():
        empty_output(EVENT_NAME).print_and_exit()
        return

    try:
        event = json.loads(raw)
    except json.JSONDecodeError:
        empty_output(EVENT_NAME).print_and_exit()
        return

    if not isinstance(event, dict):
        empty_output(EVENT_NAME).print_and_exit()
        return

    prompt = extract_prompt(event)
    if not prompt:
        empty_output(EVENT_NAME).print_and_exit()
        return

    if is_non_human_wakeup(prompt, event):
        empty_output(EVENT_NAME).print_and_exit()
        return

    try:
        import jev_model_routing
    except ModuleNotFoundError:
        # Fail open when scripts/ is absent (e.g. isolated hook sandbox or
        # before install.sh mirrors scripts/ beside hooks/).
        empty_output(EVENT_NAME).print_and_exit()
        return

    skip, _skip_reason = jev_model_routing.is_trivially_skippable(prompt)
    if skip:
        empty_output(EVENT_NAME).print_and_exit()
        return

    raw_sid = event.get("session_id")
    session_id = raw_sid if isinstance(raw_sid, str) and raw_sid.strip() else None
    raw_cwd = event.get("cwd")
    cwd = raw_cwd if isinstance(raw_cwd, str) and raw_cwd.strip() else None

    current_hash = _request_hash(prompt)
    provider = detect_provider()

    # Deduplicate /d invocations in observe mode: jev-route-injector-userprompt.py
    # already invokes scripts/jev-route.py --with-model-routing in a single Jev call.
    if mode == "observe" and os.environ.get(_INJECTOR_BYPASS_ENV) != "1" and is_d_invocation(prompt):
        _claim_turn_state(session_id, prompt, current_hash)
        empty_output(EVENT_NAME).print_and_exit()
        return

    use_sync = mode == "inject" or os.environ.get(_SYNC_ENV) == "1"
    if mode == "observe" and not use_sync:
        claimed = _claim_turn_state(session_id, prompt, current_hash)
        if claimed is None:
            # Identical prompt re-delivered (e.g. Antigravity wakeup): skip Jev and preserve state.
            empty_output(EVENT_NAME).print_and_exit()
            return
        next_idx, previous_message, previous_routing = claimed
        if _is_jev_available():
            _spawn_bg_classify(
                prompt=prompt,
                previous_message=previous_message,
                previous_routing=previous_routing,
                cwd=cwd,
                provider=provider,
                session_id=session_id,
                turn_index=next_idx,
                mode=mode,
            )
            empty_output(EVENT_NAME).print_and_exit()
            return
        # Jev unavailable: fast inline receipt without spawning a background worker.
        project = jev_model_routing.detect_project_facts(cwd)
        result = jev_model_routing.classify_turn(
            prompt,
            previous_message=previous_message,
            previous_routing=previous_routing,
            project=project,
            provider=provider,
            timeout=CLASSIFY_TIMEOUT_SECONDS,
            session_id=session_id,
            turn_index=next_idx,
            persist=True,
        )
        append_telemetry(result, mode=mode, turn_index=next_idx)
        empty_output(EVENT_NAME).print_and_exit()
        return

    # Synchronous path: inject mode or VEXJOY_MODEL_ROUTING_SYNC=1.
    prior = load_turn_state(session_id)
    if prior.get("last_request_hash") == current_hash:
        empty_output(EVENT_NAME).print_and_exit()
        return
    previous_message = prior.get("last_human_message") if isinstance(prior.get("last_human_message"), str) else None
    previous_routing = prior.get("last_routing") if isinstance(prior.get("last_routing"), dict) else None
    prev_idx = prior.get("turn_index", 0)
    next_idx = (prev_idx if isinstance(prev_idx, int) and not isinstance(prev_idx, bool) else 0) + 1

    project = jev_model_routing.detect_project_facts(cwd)
    result = jev_model_routing.classify_turn(
        prompt,
        previous_message=previous_message,
        previous_routing=previous_routing,
        project=project,
        provider=provider,
        timeout=CLASSIFY_TIMEOUT_SECONDS,
        session_id=session_id,
        turn_index=next_idx,
        persist=True,
    )

    # Always advance turn history (redacted + bounded) even when Jev is unavailable.
    recorded_idx = save_turn_state(session_id, prompt, result, request_hash=current_hash)
    append_telemetry(result, mode=mode, turn_index=recorded_idx)

    if mode == "inject" and result.get("status") == "ok":
        context_output(EVENT_NAME, build_injection(result)).print_and_exit()
        return

    empty_output(EVENT_NAME).print_and_exit()


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        hook_error(HOOK_NAME, exc)
    finally:
        sys.exit(0)
