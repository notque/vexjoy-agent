"""
Shared utilities for Claude Code hooks.

Provides common functionality used across multiple hooks:
- JSON output formatting with proper escaping
- User message support
- Cascading fallback patterns
- Error handling with degraded modes

Inspired by shared/lib patterns.
"""

from __future__ import annotations

import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

# Every hook imports this module, so its import cost is paid on every event.
# `hashlib`, `subprocess`, `tempfile`, `yaml`, `dataclasses`, and `typing`
# together cost ~35 ms at startup; each is imported inside the function that
# needs it. `__getattr__` below keeps `hook_utils.subprocess` and friends
# resolvable for callers and test patches.
TYPE_CHECKING = False
if TYPE_CHECKING:
    from typing import Any, Callable, Optional, TypeVar

    T = TypeVar("T")

_LAZY_MODULES = frozenset({"hashlib", "subprocess", "tempfile", "yaml"})


def __getattr__(name: str) -> Any:
    """Resolve lazily imported modules as module attributes."""
    if name in _LAZY_MODULES:
        import importlib

        return importlib.import_module(name)
    if name == "YAML_AVAILABLE":
        return _yaml() is not None
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def _yaml():
    """Return the PyYAML module, or None when it is not installed."""
    try:
        import yaml
    except ImportError:
        return None
    return yaml


# =============================================================================
# JSON Utilities
# =============================================================================


def json_escape(text: str) -> str:
    """
    Escape a string for safe JSON embedding.

    RFC 8259 compliant - handles all control characters.

    Args:
        text: The string to escape

    Returns:
        JSON-safe escaped string (without surrounding quotes)
    """
    # json.dumps adds quotes, we strip them
    return json.dumps(text)[1:-1]


# =============================================================================
# Hook Output Formatting
# =============================================================================


class HookOutput:
    """
    Structured hook output with user message support.

    A plain class, not a dataclass: importing `dataclasses` costs ~8 ms per
    hook start. Constructor, equality, and repr match the dataclass form.

    Attributes:
        event_name: The hook event name (SessionStart, UserPromptSubmit, etc.)
        additional_context: System context for Claude (not shown to user)
        user_message: User-facing message that MUST be shown verbatim
        metadata: Additional key-value pairs for the output
    """

    def __init__(
        self,
        event_name: str,
        additional_context: Optional[str] = None,
        user_message: Optional[str] = None,
        metadata: Optional[dict[str, Any]] = None,
    ) -> None:
        self.event_name = event_name
        self.additional_context = additional_context
        self.user_message = user_message
        self.metadata = {} if metadata is None else metadata

    def _astuple(self) -> tuple:
        return (self.event_name, self.additional_context, self.user_message, self.metadata)

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, HookOutput):
            return NotImplemented
        return self._astuple() == other._astuple()

    def __repr__(self) -> str:
        return (
            f"HookOutput(event_name={self.event_name!r}, "
            f"additional_context={self.additional_context!r}, "
            f"user_message={self.user_message!r}, metadata={self.metadata!r})"
        )

    # Events that support hookSpecificOutput per Claude Code's schema.
    # All other events must emit top-level fields or an empty object.
    # Source: https://code.claude.com/docs/en/hooks (2026-03-26)
    _HOOK_SPECIFIC_OUTPUT_EVENTS = frozenset(
        {
            "PreToolUse",
            "PostToolUse",
            "PostToolUseFailure",
            "UserPromptSubmit",
            "SessionStart",
            "SubagentStart",
            "Notification",
            "CwdChanged",
            "FileChanged",
            "Elicitation",
            "ElicitationResult",
            "WorktreeCreate",
            "PermissionRequest",
        }
    )

    def to_json(self) -> str:
        """Convert to JSON string for hook output.

        Events in ``_HOOK_SPECIFIC_OUTPUT_EVENTS`` support the
        ``hookSpecificOutput`` wrapper (PreToolUse, PostToolUse,
        PostToolUseFailure, UserPromptSubmit, SessionStart, SubagentStart,
        Notification, CwdChanged, FileChanged, Elicitation,
        ElicitationResult, WorktreeCreate, PermissionRequest).

        All other events (Stop, SubagentStop, StopFailure, PreCompact,
        PostCompact, TaskCreated, TaskCompleted, TeammateIdle, ConfigChange,
        WorktreeRemove, SessionEnd, InstructionsLoaded) must emit top-level
        fields or ``{}`` — wrapping them causes a JSON validation error in
        Claude Code.
        """
        if self.event_name in self._HOOK_SPECIFIC_OUTPUT_EVENTS:
            inner: dict[str, Any] = {"hookEventName": self.event_name}

            if self.user_message:
                inner["userMessage"] = self.user_message

            if self.additional_context:
                inner["additionalContext"] = self.additional_context

            inner.update(self.metadata)
            return json.dumps({"hookSpecificOutput": inner})

        # Non-supported events: emit top-level fields or empty object.
        output: dict[str, Any] = {}
        output.update(self.metadata)
        return json.dumps(output)

    def print_and_exit(self, exit_code: int = 0) -> None:
        """Print JSON output and exit."""
        print(self.to_json())
        sys.exit(exit_code)


def empty_output(event_name: str) -> HookOutput:
    """Create an empty hook output (no injection)."""
    return HookOutput(event_name=event_name)


def context_output(event_name: str, context: str) -> HookOutput:
    """Create hook output with additional context."""
    return HookOutput(event_name=event_name, additional_context=context)


def user_message_output(event_name: str, message: str, context: Optional[str] = None) -> HookOutput:
    """
    Create hook output with a mandatory user message.

    User messages MUST be displayed verbatim by Claude at the start
    of the response. They are used for critical notifications,
    warnings, and action-required messages.

    Args:
        event_name: Hook event name
        message: User-facing message (displayed verbatim)
        context: Optional additional context (not shown to user)

    Returns:
        HookOutput with user_message set
    """
    return HookOutput(event_name=event_name, user_message=message, additional_context=context)


# =============================================================================
# Cascading Fallback Pattern
# =============================================================================


def with_fallback(
    primary: Callable[[], T],
    fallback: Callable[[], T],
    error_message: Optional[str] = None,
) -> T:
    """
    Execute primary function, fall back on failure.

    Args:
        primary: Primary function to try
        fallback: Fallback function if primary fails
        error_message: Optional message to log on fallback

    Returns:
        Result from primary or fallback
    """
    try:
        return primary()
    except Exception as e:
        if error_message:
            print(f"Warning: {error_message}: {e}", file=sys.stderr)
        return fallback()


def cascading_fallback(
    *funcs: Callable[[], T],
    default: T,
    error_prefix: str = "Fallback",
) -> T:
    """
    Try multiple functions in sequence, return first success.

    This implements a cascading fallback architecture:
    Priority: func1 → func2 → ... → default

    Args:
        *funcs: Functions to try in order
        default: Value to return if all fail
        error_prefix: Prefix for error messages

    Returns:
        First successful result or default

    Example:
        result = cascading_fallback(
            try_with_yaml,
            try_with_regex,
            try_with_basic,
            default="",
            error_prefix="YAML parsing"
        )
    """
    for i, func in enumerate(funcs):
        try:
            return func()
        except Exception as e:
            print(f"Warning: {error_prefix} attempt {i + 1} failed: {e}", file=sys.stderr)

    return default


# =============================================================================
# Environment Utilities
# =============================================================================


def get_project_dir() -> Path:
    """Get the Claude project directory from environment."""
    return Path(os.environ.get("CLAUDE_PROJECT_DIR", ".")).resolve()


def _usable_session_id(value: object) -> Optional[str]:
    """Return *value* when it can safely name a per-session file, else None.

    Session ids end up in file names (``/tmp/claude-<prefix>-<id>.state``), so
    an id with a path separator, a control character, or the name ``.``/``..``
    is not used.
    """
    if not isinstance(value, str) or not value or len(value) > 128 or value in (".", ".."):
        return None
    if "/" in value or "\\" in value or any(ord(c) < 32 or ord(c) == 127 for c in value):
        return None
    return value


def get_session_id(event: Optional[dict] = None) -> str:
    """Return the session id for per-session state.

    Order: the ``session_id`` in the hook input *event* (Claude Code sends it
    on every event and never sets ``CLAUDE_SESSION_ID``), then the
    ``CLAUDE_SESSION_ID`` env var (set by the Codex and Antigravity adapters),
    then a PPID + hour hash. The hash changes whenever the parent process does,
    so state keyed on it does not survive across hook calls.
    """
    if isinstance(event, dict):
        session_id = _usable_session_id(event.get("session_id"))
        if session_id:
            return session_id

    session_id = _usable_session_id(os.environ.get("CLAUDE_SESSION_ID"))
    if session_id:
        return session_id

    # Generate more unique fallback: PPID + process start time hash
    import hashlib
    import time

    ppid = os.getppid()
    # Use current time truncated to session start (rough approximation)
    time_component = str(int(time.time() // 3600))  # Hour-based bucket
    unique_str = f"{ppid}-{time_component}"
    return hashlib.md5(unique_str.encode()).hexdigest()[:12]


def get_state_file(prefix: str, event: Optional[dict] = None) -> Path:
    """
    Get a session-specific state file path.

    Args:
        prefix: Prefix for the state file name
        event: The parsed hook input, so the file is keyed on its session_id

    Returns:
        Path to state file in /tmp
    """
    session_id = get_session_id(event)
    if os.name == "nt":
        import tempfile

        return Path(tempfile.gettempdir()) / f"claude-{prefix}-{session_id}.state"
    return Path(f"/tmp/claude-{prefix}-{session_id}.state")


# =============================================================================
# File Discovery
# =============================================================================


# Common directories to exclude when scanning
EXCLUDE_DIRS = {
    ".git",
    "node_modules",
    "vendor",
    ".venv",
    "venv",
    "dist",
    "build",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
}


def discover_files(
    root: Path,
    pattern: str,
    exclude_dirs: Optional[set[str]] = None,
) -> list[Path]:
    """
    Discover files matching a pattern, excluding common directories.

    Args:
        root: Root directory to search
        pattern: Glob pattern (e.g., "CLAUDE.md", "*.py")
        exclude_dirs: Additional directories to exclude

    Returns:
        List of matching file paths
    """
    excludes = EXCLUDE_DIRS | (exclude_dirs or set())
    found = []

    try:
        for path in root.rglob(pattern):
            # Skip if in excluded directory
            if any(part in excludes for part in path.parts):
                continue
            # Skip symlinks for security
            if path.is_symlink():
                continue
            if path.is_file():
                found.append(path)
    except OSError:
        # Best-effort discovery: if we hit a filesystem error while walking
        # (e.g., permission denied), return any files found so far rather
        # than failing the entire hook.
        pass

    return found


# =============================================================================
# YAML Frontmatter Parsing (with fallback)
# =============================================================================


def parse_frontmatter(content: str) -> Optional[dict[str, Any]]:
    """
    Parse YAML frontmatter from markdown content.

    Implements cascading fallback:
    1. Try PyYAML if available (same block-scalar-aware behavior as
       scripts/lib/frontmatter.py's parser; kept independent here so hooks
       stay self-contained in hooks-only deployment mirrors).
    2. Fall back to a simple regex parser for common fields.

    Args:
        content: Markdown file content

    Returns:
        Parsed frontmatter dict or None
    """
    # Check for frontmatter markers
    if not content.startswith("---"):
        return None

    # Find end of frontmatter
    end_match = content.find("\n---", 3)
    if end_match == -1:
        return None

    frontmatter = content[4:end_match].strip()

    # Try YAML parser first
    yaml = _yaml()
    if yaml is not None:
        try:
            loaded = yaml.safe_load(frontmatter)
            return loaded if isinstance(loaded, dict) else None
        except yaml.YAMLError:
            pass

    # Fallback: simple regex parser for common fields
    return _parse_frontmatter_regex(frontmatter)


def _parse_frontmatter_regex(content: str) -> dict[str, Any]:
    """Simple regex-based frontmatter parser for common fields."""
    import re

    result: dict[str, Any] = {}

    # Match simple key: value patterns
    for line in content.split("\n"):
        line = line.strip()
        if not line or line.startswith("#"):
            continue

        match = re.match(r"^(\w+):\s*(.+)$", line)
        if match:
            key, value = match.groups()
            # Strip quotes if present
            value = value.strip().strip("\"'")
            result[key] = value

    return result


# =============================================================================
# Logging Utilities
# =============================================================================


def log_info(message: str) -> None:
    """Log info message to stderr (won't interfere with JSON output)."""
    print(f"[info] {message}", file=sys.stderr)


def log_warning(message: str) -> None:
    """Log warning message to stderr."""
    print(f"[warn] {message}", file=sys.stderr)


def log_error(message: str) -> None:
    """Log error message to stderr."""
    print(f"[error] {message}", file=sys.stderr)


# =============================================================================
# Loud Hook Error Helper
# =============================================================================

# JSONL log for hook errors — enables validate-hook-health to surface repeat
# offenders without needing CLAUDE_HOOKS_DEBUG set.
_DEFAULT_HOOK_ERRORS_PATH = Path.home() / ".claude" / "learning" / "hook-errors.jsonl"


def _hook_errors_path() -> Path:
    """Resolve the error log at call time so tests and operators can isolate it."""
    override = os.environ.get("CLAUDE_HOOK_ERRORS_PATH")
    return Path(override) if override else _DEFAULT_HOOK_ERRORS_PATH


# Path components that mark a file as credential-adjacent. Matched against
# whole path segments (never substrings), so "assh/" or "renv/" cannot match.
_SENSITIVE_PATH_DIRS = frozenset({".ssh", ".gnupg", ".aws", ".azure", ".kube", ".gcloud"})

# Basename patterns for credential-shaped files.
_SENSITIVE_BASENAME_RE = None


def _sensitive_basename_pattern():
    """Lazy-compile the sensitive-basename regex."""
    global _SENSITIVE_BASENAME_RE
    if _SENSITIVE_BASENAME_RE is None:
        import re

        _SENSITIVE_BASENAME_RE = re.compile(
            r"^(\.env(\..*)?|.*\.(pem|key|p12|pfx)|id_[a-z0-9]+(\.pub)?"
            r"|.*credentials.*|.*secret.*|token\.json|\.tokens|\.netrc|\.npmrc|\.pypirc)$",
            re.IGNORECASE,
        )
    return _SENSITIVE_BASENAME_RE


def is_sensitive_path(path: str) -> bool:
    """True when a file path looks credential- or secret-bearing.

    Hooks that echo file paths into model-visible context (e.g. subagent
    warmstart) must drop these entirely — surfacing even the *path* of a key
    file to a subagent prompt leaks information and invites a follow-up read.

    Args:
        path: Absolute or relative file path string.

    Returns:
        True if any path segment is a credential directory (.ssh, .gnupg,
        .aws, ...) or the basename is credential-shaped (.env*, *.pem, *.key,
        id_*, *credentials*, *secret*, token.json, ...).
    """
    if not path:
        return False
    segments = [s for s in path.replace("\\", "/").split("/") if s]
    if any(seg in _SENSITIVE_PATH_DIRS for seg in segments):
        return True
    return bool(segments and _sensitive_basename_pattern().match(segments[-1]))


def _redact_secrets(text: str) -> str:
    """Strip secrets from error and telemetry text via ``secret_redact``."""
    if not text:
        return text
    if TYPE_CHECKING:
        from .secret_redact import redact_text
    else:
        try:
            from secret_redact import redact_text
        except ImportError:
            from .secret_redact import redact_text

    return str(redact_text(text))


def _tighten_if_owned(fd: int) -> None:
    """Set an open file to 0600 when the current user owns it and it is group/other accessible.

    A file owned by someone else is left alone. No-op where uid or fchmod is unavailable.
    """
    getuid = getattr(os, "getuid", None)
    fchmod = getattr(os, "fchmod", None)
    if getuid is None or fchmod is None:
        return
    try:
        st = os.fstat(fd)
        if st.st_uid == getuid() and st.st_mode & 0o077:
            fchmod(fd, 0o600)
    except OSError:
        pass


def ensure_owner_only_dir(path: Path) -> None:
    """Create ``path`` (and parents) if missing; the directory itself is created 0700.

    An existing directory is never chmodded.
    """
    path.mkdir(parents=True, exist_ok=True, mode=0o700)


def ensure_owner_only_file(path: Path) -> None:
    """Create ``path`` as an empty 0600 file if missing, or tighten it to 0600 if the current user owns it.

    For files another library opens itself (SQLite databases): call before the
    first connect so the database, and the -wal/-shm files SQLite gives the same
    mode, never exist group- or world-readable. Best-effort: an OSError (read-only
    file or directory) is left for the caller's own open to report.
    """
    try:
        fd = os.open(str(path), os.O_RDONLY | os.O_CREAT, 0o600)
    except OSError:
        return
    try:
        _tighten_if_owned(fd)
    finally:
        os.close(fd)


def open_owner_only_append(path: Path, follow_symlinks: bool = True):
    """Open ``path`` for text append, creating it 0600; an existing file is tightened only if owned.

    The mode is passed to os.open, so a new file is never briefly readable by
    others, whatever the umask. ``follow_symlinks=False`` refuses a symlink at
    ``path`` (OSError), for files in shared directories such as /tmp.
    """
    flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT
    if not follow_symlinks:
        flags |= getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(str(path), flags, 0o600)
    try:
        _tighten_if_owned(fd)
        return os.fdopen(fd, "a", encoding="utf-8")
    except BaseException:
        os.close(fd)
        raise


def hook_debug_enabled() -> bool:
    """True when CLAUDE_HOOKS_DEBUG is set (the toolkit's hook debugging switch)."""
    return bool(os.environ.get("CLAUDE_HOOKS_DEBUG"))


def append_hook_debug_log(path: Path, line: str) -> None:
    """Append one line to a hook debug log, only when hook debugging is on.

    The log is created 0600. The log lives in a shared directory (/tmp), so a
    file another account owns is never written to and a symlink is never
    followed. Never raises.
    """
    if not hook_debug_enabled():
        return
    try:
        with open_owner_only_append(path, follow_symlinks=False) as f:
            getuid = getattr(os, "getuid", None)
            if getuid is not None and os.fstat(f.fileno()).st_uid != getuid():
                return
            f.write(line + "\n")
    except Exception:
        pass


def hook_error(hook_name: str, exc: BaseException) -> None:
    """Unconditional one-liner to stderr + append to hook-errors.jsonl.

    Always called. Full traceback only under CLAUDE_HOOKS_DEBUG.
    Never raises — swallows all internal failures so hooks stay non-blocking.
    """
    exc_type = type(exc).__name__
    exc_msg = _redact_secrets(str(exc))
    # Unconditional one-liner — always visible.
    try:
        print(f"[{hook_name}] HOOK-ERROR: {exc_type}: {exc_msg}", file=sys.stderr)
    except Exception:
        pass

    # Full traceback only when debugging.
    if os.environ.get("CLAUDE_HOOKS_DEBUG"):
        try:
            import traceback

            traceback.print_exc(file=sys.stderr)
        except Exception:
            pass

    # Append to JSONL log (best-effort, never blocks).
    try:
        entry = json.dumps(
            {
                "ts": datetime.now(tz=timezone.utc).isoformat(),
                "hook": hook_name,
                "type": exc_type,
                "msg": exc_msg[:500],
            }
        )
        path = _hook_errors_path()
        ensure_owner_only_dir(path.parent)
        try:
            if path.is_file() and path.stat().st_size > 5 * 1024 * 1024:
                os.replace(path, path.with_suffix(".jsonl.1"))
        except OSError:
            pass
        with open_owner_only_append(path) as f:
            f.write(entry + "\n")
    except Exception:
        pass


# =============================================================================
# Governance Event Recording (enriched wrapper)
# =============================================================================

# Governance dedup window, in seconds. One event is kept per window for each
# (session, event type, tool, hook, command head, blocked) combination.
_GOV_DEDUP_WINDOW_S = 1.0

# In-process fast path only. Each hook invocation is a new process, so the
# dedup that works across processes is the deterministic event id below.
_GOV_DEDUP: dict[str, float] = {}


def _governance_event_id(window: int, *parts: object) -> str:
    """The id every process derives for the same governance event in the same window.

    ``governance_events.id`` is the primary key and the insert is ``INSERT OR
    IGNORE``, so SQLite drops a second process's copy atomically. No extra query
    runs, and no schema changes.
    """
    import hashlib  # lazy: only deny paths record governance events

    digest = hashlib.sha256("\x1f".join(str(p) for p in parts).encode("utf-8", "replace")).hexdigest()[:16]
    return f"gov-{int(window * _GOV_DEDUP_WINDOW_S * 1000)}-{digest}"


def _redact_command_head(command: str, max_len: int = 80) -> str:
    """First ~80 chars of a command with secrets stripped before truncation."""
    return _redact_secrets(command)[:max_len]


def record_governance(
    event_type: str,
    *,
    hook_name: str = "",
    tool_name: str = "",
    hook_phase: str = "",
    severity: str = "",
    blocked: bool = False,
    event: dict | None = None,
    command: str = "",
    sub_rule: str = "",
) -> str | None:
    """Enriched governance event recording with dedup and payload.

    Wraps learning_db_v2.record_governance_event with:
    - session_id extracted from event or environment
    - payload with hook name and redacted command head
    - dedup across processes: an identical event (same session, event type, tool,
      hook, command head, target file, and blocked flag) in the same
      ``_GOV_DEDUP_WINDOW_S`` window maps to one row. A different session,
      hook, command, or target file is a different event and is always
      recorded. The target file comes from the event's ``tool_input``; without
      it, two blocked edits of different files in one window were one row.

    Never raises. Returns the event id, or None on failure. A duplicate caught
    in this process returns None; one caught by the database returns the id of
    the row already stored.
    """
    try:
        # Extract session_id
        session_id = None
        if event and isinstance(event, dict):
            session_id = event.get("session_id")
        if not session_id:
            session_id = os.environ.get("CLAUDE_SESSION_ID")

        # Build payload
        payload: dict[str, Any] = {}
        if hook_name:
            payload["hook"] = hook_name
        if sub_rule:
            payload["sub_rule"] = sub_rule
        if command:
            payload["command_head"] = _redact_command_head(command)

        # Edit-style tools carry no command: the file is what tells two apart.
        target = ""
        tool_input = event.get("tool_input") if isinstance(event, dict) else None
        if isinstance(tool_input, dict):
            target = str(tool_input.get("file_path") or tool_input.get("notebook_path") or "")

        now = time.time()
        window = int(now // _GOV_DEDUP_WINDOW_S)
        event_id = _governance_event_id(
            window,
            session_id,
            event_type,
            tool_name,
            hook_phase,
            severity,
            hook_name,
            payload.get("command_head", ""),
            target,
            int(bool(blocked)),
        )
        if _GOV_DEDUP.get(event_id) is not None:
            return None  # suppressed: this process already recorded it
        _GOV_DEDUP[event_id] = now

        from learning_db_v2 import record_governance_event

        recorded = record_governance_event(
            event_type,
            session_id=session_id,
            tool_name=tool_name,
            hook_phase=hook_phase,
            severity=severity,
            payload=payload if payload else None,
            blocked=blocked,
            event_id=event_id,
        )
        return str(recorded) if recorded is not None else None
    except Exception:
        return None


def deny_tool_use(event_name: str, reason: str) -> None:
    """Output a structured deny decision for PreToolUse/SubagentStop hooks.

    Public utility for simpler hooks that only need a deny decision without
    the governance recording and stderr logging that pretool-unified-gate's
    ``_block()`` provides.

    Prints the JSON permissionDecision format that Claude Code expects to stdout,
    then returns. The caller is responsible for calling sys.exit(0) afterwards.

    The reason is surfaced to the model so it can adapt its approach.

    Args:
        event_name: Hook event name (e.g. "PreToolUse", "SubagentStop").
        reason: Human-readable explanation shown to the model.
    """
    output = {
        "hookSpecificOutput": {
            "hookEventName": event_name,
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        }
    }
    print(json.dumps(output))


# ===== Schema-Compatibility Helpers (PostToolUse) =====


def get_tool_result(event: dict) -> object:
    """Return the normalized tool result from a PostToolUse event.

    Handles both Claude/Codex ('tool_result') and Factory CLI
    ('tool_response') schemas. Returns {} if neither key is present.
    When the value is a string (observed in production), wraps it as
    {"output": value} so downstream callers like is_tool_error() and
    get_tool_output() work without isinstance guards.
    """
    for key in ("tool_result", "tool_response"):
        if key in event:
            val = event[key]
            if isinstance(val, (dict, list)):
                return val
            if isinstance(val, str):
                return {"output": val}
            if val is None:
                return {}
            return {}
    return {}


def get_tool_input(event: dict) -> dict:
    """Return the tool input as a dict from a hook event.

    Handles three observed payload shapes:
      1. dict  -- the normal case (returned as-is)
      2. JSON string -- the string is parsed and returned as a dict
      3. bare string -- returned as {"command": value} for Bash compat
      4. missing/None/other -- returns {}

    Callers can safely do ``get_tool_input(event).get("command", "")``
    without an isinstance guard.
    """
    raw: object = None
    for key in ("tool_input", "input"):
        candidate = event.get(key)
        if isinstance(candidate, (dict, str)):
            raw = candidate
            break
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        if not raw:
            return {}
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                return parsed
        except (json.JSONDecodeError, ValueError):
            pass
        # Bare string (e.g. a command) -- wrap so .get("command") works
        return {"command": raw}
    return {}


def get_tool_output(result: object) -> str:
    """Return the tool's stdout/output string.

    Claude/Codex use 'output'; Factory uses 'stdout'.

    Note: key presence, not truthiness, determines the field — an empty
    'output' key returns '' without falling through to 'stdout'.
    """
    if isinstance(result, str):
        return result
    if isinstance(result, list):
        return "\n".join(filter(None, (get_tool_output(item) for item in result)))
    if not isinstance(result, dict):
        return ""
    if "output" in result:
        return result["output"] or ""
    if "stdout" in result:
        return result["stdout"] or ""
    text_val = result.get("text")
    if isinstance(text_val, str):
        return text_val
    if "content" in result:
        return get_tool_output(result["content"])
    return ""


def is_tool_error(result: object) -> bool:
    """Detect tool failure across schemas.

    Claude/Codex set is_error=True; Factory exposes exitCode (non-zero = error).
    """
    if isinstance(result, list):
        return any(is_tool_error(item) for item in result)
    if not isinstance(result, dict):
        return False
    if "is_error" in result:
        return bool(result["is_error"])
    code = result.get("exitCode")
    return code is not None and code != 0


# =============================================================================
# Working-tree diff / reviewable-content gating / async rewake
#
# Promoted from hooks/security-review-hook.py so any hook that needs to reason
# about the git working-tree diff (Stop rewake, security review, etc.) shares a
# single implementation. These are import-and-call utilities — not auto-applied.
# =============================================================================


def working_tree_diff(cwd: Optional[str], timeout: int = 15) -> str:
    """Return the working-tree diff (tracked changes vs HEAD) for `cwd`.

    Fails closed to an empty string on any error (non-repo, git missing,
    timeout) so callers can treat "no diff" and "couldn't diff" the same way.
    """
    import subprocess

    try:
        result = subprocess.run(
            ["git", "diff", "--no-color", "HEAD"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            cwd=cwd or None,
        )
    except (subprocess.TimeoutExpired, OSError):
        return ""
    if result.returncode != 0:
        return ""
    return result.stdout


def diff_post_image_ext(header_line: str) -> Optional[str]:
    """Extract the lowercased extension of a unified-diff post-image path.

    `header_line` is a ``+++ `` line. Returns None for ``/dev/null``
    (deletions) or when the post-image path has no extension.
    """
    path = header_line[4:].strip()
    if not path or path == "/dev/null":
        return None
    # Strip git's `b/` prefix (and the rare `i/`/`w/`/`c/`/`o/` prefixes).
    if len(path) > 2 and path[1] == "/" and path[0] in "abciwo":
        path = path[2:]
    dot = path.rfind(".")
    slash = path.rfind("/")
    if dot == -1 or dot < slash:
        return None
    return path[dot:].lower()


def has_reviewable_content(diff: str, scannable_exts: frozenset[str]) -> bool:
    """Return True only if `diff` is security-relevant.

    Security-relevant means: at least one file whose extension is in
    `scannable_exts` has at least one ADDED content line. The caller supplies
    `scannable_exts` (e.g. the scanner's SUPPORTED_EXTENSIONS minus doc types)
    so this helper stays decoupled from any particular rule engine.

    - Pure deletions (only ``-`` lines) cannot introduce a vulnerability → False.
    - Files whose extension is not in `scannable_exts` (docs/config) → ignored.
    - Mode-only / pure-rename diffs (no added content lines) → False.

    An added line in a scannable file (e.g. a new dangerous-eval call in a
    ``.py``) MUST pass this gate — true positives are preserved.
    """
    current_scannable = False  # is the file in the current diff block scannable?
    for line in diff.splitlines():
        if line.startswith("+++ "):
            ext = diff_post_image_ext(line)
            current_scannable = ext in scannable_exts if ext is not None else False
            continue
        if line.startswith("diff --git "):
            current_scannable = False
            continue
        if current_scannable and line.startswith("+") and not line.startswith("+++"):
            return True
    return False


def normalize_diff_for_fingerprint(diff: str) -> str:
    """Strip volatile-only noise from a unified diff before fingerprinting.

    The dedup fingerprint must be stable across re-fires that carry the SAME
    semantic change. Raw ``git diff`` output embeds a few volatile fields that
    churn even when the file paths and hunks are unchanged — most importantly
    the ``index <oldsha>..<newsha> <mode>`` line, whose blob SHAs change whenever
    a build artifact is regenerated (e.g. ``static/game/*`` rebuilds produce the
    same hunks but fresh blob SHAs). Hashing the raw bytes therefore misses the
    duplicate and re-reviews the identical change over and over.

    This normalizer removes ONLY those volatile lines, preserving everything
    that defines WHAT changed:

    Dropped (volatile, carry no review signal):
      - ``index <sha>..<sha>[ mode]`` — blob SHAs / churn on rebuild
      - ``old mode`` / ``new mode``   — bare permission churn
      - ``deleted file mode`` / ``new file mode`` — mode digits only
      - ``similarity index NN%`` / ``dissimilarity index NN%`` — rename heuristic noise

    Kept (load-bearing — ANY change here yields a new fingerprint → full review):
      - ``diff --git a/... b/...`` headers (file paths)
      - ``--- `` / ``+++ `` headers (file paths)
      - ``rename from`` / ``rename to`` (path moves are real changes)
      - every ``@@`` hunk header and every ``+``/``-``/context line

    Hardening-preserving: this only collapses byte-noise to a stable form; it
    never widens what counts as "the same diff" beyond identical paths + hunks.
    A new file, a changed hunk, or a renamed path all still differ here.
    """
    out = []
    for line in diff.split("\n"):
        if line.startswith("index "):
            continue
        if line.startswith("old mode ") or line.startswith("new mode "):
            continue
        if line.startswith("deleted file mode ") or line.startswith("new file mode "):
            continue
        if line.startswith("similarity index ") or line.startswith("dissimilarity index "):
            continue
        out.append(line)
    return "\n".join(out)


class DiffDedup:
    """Working-tree-diff dedup with atomic state + opt-in TTL.

    Hashes ``sha256(cwd, normalize_diff_for_fingerprint(diff))`` so different
    repos with identical diffs do not collide, and so re-fires of the SAME
    semantic change (same paths + same hunks) fingerprint identically even when
    git's volatile blob-SHA / mode noise churns underneath. State persists to a
    JSON file via atomic write (tempfile in the same dir + ``os.replace``). By
    default dedup is permanent — the same fingerprint means the same review until
    the diff actually changes; a non-matching hash overwrites the old record
    (self-healing).

    A positive ``ttl_seconds`` re-enables a time window: a hash match older than
    the TTL is treated as a miss.
    """

    def __init__(self, state_dir: Path, state_file: Path, ttl_seconds: int = 0):
        self.state_dir = Path(state_dir)
        self.state_file = Path(state_file)
        self.ttl_seconds = ttl_seconds if ttl_seconds and ttl_seconds > 0 else 0

    def signature(self, cwd: Optional[str], diff: str) -> str:
        """Hash (cwd, normalized-diff) so identical changes fingerprint stably.

        The diff is first run through ``normalize_diff_for_fingerprint`` to drop
        volatile-only noise (blob-SHA index lines, bare mode churn) while keeping
        file paths and hunks. ``cwd`` keeps different repos with identical diffs
        from colliding. Fails open: if normalization ever raises, fall back to
        hashing the raw diff (the original byte-identical behavior).
        """
        import hashlib

        try:
            normalized = normalize_diff_for_fingerprint(diff)
        except Exception:
            normalized = diff
        h = hashlib.sha256()
        h.update((cwd or "").encode("utf-8", errors="replace"))
        h.update(b"\x00")
        h.update(normalized.encode("utf-8", errors="replace"))
        return h.hexdigest()

    def _load(self) -> dict:
        try:
            if self.state_file.exists():
                loaded = json.loads(self.state_file.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    return loaded
        except (json.JSONDecodeError, OSError, ValueError):
            pass
        return {}

    def is_duplicate(self, cwd: Optional[str], diff: str) -> tuple[bool, Optional[str]]:
        """Return (is_duplicate, last_seen_iso).

        A hash match is permanent unless ``ttl_seconds`` is positive, in which
        case a match older than the TTL is treated as a miss.
        """
        state = self._load()
        if state.get("hash") != self.signature(cwd, diff):
            return False, None
        if self.ttl_seconds > 0:
            try:
                last_ts = float(state.get("ts", 0))
            except (TypeError, ValueError):
                return False, None
            if (time.time() - last_ts) > self.ttl_seconds:
                return False, None
        return True, state.get("ts_iso")

    def record(self, cwd: Optional[str], diff: str) -> None:
        """Persist the current (cwd, diff) signature. Silent on failure —
        dedup persistence is best-effort and must never block a hook."""
        now = time.time()
        state = {
            "hash": self.signature(cwd, diff),
            "ts": now,
            "ts_iso": datetime.fromtimestamp(now, tz=timezone.utc).isoformat(),
            "cwd": cwd or "",
        }
        try:
            if TYPE_CHECKING:
                from .atomic_io import atomic_write_text
            else:
                try:
                    from .atomic_io import atomic_write_text
                except ImportError:
                    from atomic_io import atomic_write_text

            self.state_dir.mkdir(parents=True, exist_ok=True)
            atomic_write_text(self.state_file, json.dumps(state))
        except Exception:
            # At worst we double-review on the next event — the existing behavior.
            pass


PENDING_ADVISORY_DIR = Path.home() / ".claude" / "state" / "pending-advisories"


def defer_advisory(session_id: str | None, source: str, message: str, summary: str) -> bool:
    """Queue an advisory for the NEXT user prompt instead of rewaking the model.

    A rewake (exit 2) forces a full-context generation to read an advisory the
    model cannot act on until the user speaks again. Deferral delivers the same
    text as additionalContext on the next UserPromptSubmit (see
    hooks/pending-advisory-injector-userprompt.py) at zero generation cost.
    Never raises. Returns True when the advisory was written.
    """
    if not session_id or not isinstance(session_id, str) or "/" in session_id or "\\" in session_id:
        return False
    if session_id in (".", ".."):
        return False
    try:
        PENDING_ADVISORY_DIR.mkdir(parents=True, exist_ok=True)
        path = PENDING_ADVISORY_DIR / f"{session_id}.jsonl"
        row = {"ts": time.time(), "source": source, "summary": summary, "message": message}
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row) + "\n")
        return True
    except Exception:
        return False


def async_rewake(message: str, summary: str) -> None:
    """Emit an asyncRewake signal: rewakeSummary on stdout, context on stderr,
    then exit 2 (the asyncRewake signal that mirrors the official plugin).

    Does not return — always raises SystemExit(2). `summary` is the one-liner
    shown to the user; `message` is the full rewake context for the agent.
    """
    print(json.dumps({"rewakeSummary": summary}), flush=True)
    sys.stderr.write(message)
    sys.exit(2)
