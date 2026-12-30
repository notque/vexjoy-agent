#!/usr/bin/env python3
# hook-version: 1.0.1
"""Run a VexJoy Claude hook against the Antigravity CLI (agy) hooks.json protocol.

Translates Antigravity's camelCase hook stdin payloads (`conversationId`,
`workspacePaths`, `toolCall`, `lastUserInput`, `transcriptPath`, `modelName`)
into VexJoy's Claude-compatible hook input contract (`session_id`, `cwd`,
`tool_name`, `tool_input`, `prompt`, `transcript_path`), executes the target
VexJoy hook script, and converts its exit code and stdout into Antigravity's
per-event JSON output schema:

  - SessionStart / PreInvocation: `{"injectSteps": [{"systemMessage": {"systemMessage": "..."}}]}` or `{}`
  - PostInvocation: `{"injectSteps": [...], "terminationBehavior": "force_continue"|"terminate"}` or `{}`
  - PreToolUse: `{"decision": "allow"|"deny"|"ask"|"force_ask", "reason": "...", "overwrite": {...}}`
  - PostToolUse: `{}` (advisory outputs are queued per conversationId and drained on PreInvocation)
  - Stop: `{"decision": "continue"|"allow", "reason": "..."}`

stdin is read with the --timeout bound; a pipe left open past it gets the
--failure-policy answer. The deferred queue keeps each message in its own file,
so no writer can overwrite another's. Its last-resort directory is a
per-user, owner-only (0700) one under the system temp dir; when that path is a
symlink, another user's, or open to others, nothing is queued there.
"""

from __future__ import annotations

import sys  # vexjoy-pyguard

if sys.version_info < (3, 10):  # vexjoy-pyguard adapter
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
    _a = sys.argv[sys.argv.index("--failure-policy") + 1 :] if "--failure-policy" in sys.argv else []
    sys.exit(2 if _a[:1] == ["closed"] else 0)

import argparse
import copy
import json
import os
import re
import stat
import subprocess
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any

_LIB_DIR = str(Path(__file__).resolve().parent / "lib")
if _LIB_DIR not in sys.path:
    sys.path.insert(0, _LIB_DIR)
from stdin_timeout import read_stdin_optional

try:
    import fcntl
except ImportError:  # Windows
    fcntl = None
    import msvcrt

AGY_EVENTS = (
    "SessionStart",
    "PreInvocation",
    "PostInvocation",
    "PreToolUse",
    "PostToolUse",
    "Stop",
)
CLAUDE_EVENT_FOR_AGY = {
    "SessionStart": "SessionStart",
    "PreInvocation": "UserPromptSubmit",
    "PostInvocation": "Stop",
    "PreToolUse": "PreToolUse",
    "PostToolUse": "PostToolUse",
    "Stop": "Stop",
}
FAILURE_POLICIES = ("open", "closed")
_MAX_CHILD_OUTPUT = 1_048_576
_SAFE_ID_RE = re.compile(r"[^A-Za-z0-9._-]+")


class AdapterError(RuntimeError):
    """A conversion or child-hook result cannot be represented safely."""


# Hooks run in parallel, so each message is its own file, published by rename:
#   queued-<conversation hash>~<time stamp>~<writer>~<random>.json
# A drain delivers a file only when it renamed, read, and deleted it itself. The
# renamed file keeps a queue name, so a drain killed midway leaves it pending.
# This holds with no lock. The lock keeps drains from splitting a batch and older
# versions, which rewrite deferred-<id>.json, from racing its pickup. The wait is
# capped: past it the operation runs unlocked rather than stall.
_QUEUE_LOCK_NAME = "deferred.lock"
_LOCK_WAIT_SECONDS = 1.0
_LOCK_POLL_SECONDS = 0.01
_STALE_TEMP_SECONDS = 86_400  # a temp file this old belongs to a killed writer
_last_stamp = 0  # planted-bug: ok - any stamp before now will do


def _private_fallback_dir() -> Path | None:
    """The per-user queue directory under the system temp dir, made 0700.

    Returns None when the path is a symlink or not a directory, belongs to
    another user, or is open to group or other: advisories are then dropped
    rather than written where someone else can read or redirect them.
    """
    getuid = getattr(os, "getuid", None)
    name = "vexjoy-agy-deferred" + (f"-{getuid()}" if getuid is not None else "")
    path = Path(tempfile.gettempdir()) / name
    try:
        path.mkdir(mode=0o700, exist_ok=True)
        info = os.lstat(path)
    except OSError:
        return None
    if not stat.S_ISDIR(info.st_mode):
        return None
    if getuid is not None and (info.st_uid != getuid() or info.st_mode & 0o077):
        return None
    return path


def _deferred_dir() -> Path | None:
    env_dir = os.environ.get("VEXJOY_AGY_DEFERRED_DIR")
    if env_dir:
        return Path(env_dir)
    state_dir = os.environ.get("VEXJOY_STATE_DIR")
    if state_dir:
        return Path(state_dir) / "agy-deferred"
    gemini_dir = Path.home() / ".gemini" / "state" / "agy-deferred"
    try:
        gemini_dir.mkdir(parents=True, exist_ok=True)
        return gemini_dir
    except OSError:
        return _private_fallback_dir()


def _deferred_path(conversation_id: str) -> Path | None:
    directory = _deferred_dir()
    if directory is None:
        return None
    safe_id = _SAFE_ID_RE.sub("_", conversation_id.strip() or "default")[:80]
    return directory / f"deferred-{safe_id}.json"


def _try_lock(fd: int) -> bool:
    """One non-blocking exclusive-lock attempt; True when the lock is held."""
    try:
        if fcntl is not None:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        else:
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
    except BlockingIOError:
        return False
    except OSError:
        if fcntl is not None:
            raise  # locking unsupported here: the caller goes ahead unlocked
        return False  # msvcrt reports contention as a plain OSError
    return True


@contextmanager
def _queue_lock(directory: Path):
    """Hold the queue lock for one operation, waiting at most _LOCK_WAIT_SECONDS.
    On timeout, or where locking is unavailable, the body runs unlocked.
    Closing the descriptor releases the lock."""
    fd = None
    try:
        flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(str(directory / _QUEUE_LOCK_NAME), flags, 0o600)
        deadline = time.monotonic() + _LOCK_WAIT_SECONDS
        while not _try_lock(fd) and time.monotonic() < deadline:
            time.sleep(_LOCK_POLL_SECONDS)
    except OSError:
        pass
    try:
        yield
    finally:
        if fd is not None:
            os.close(fd)


def _write_queue(path: Path, items: list[str]) -> None:
    """Replace *path* atomically through a temp file only this writer uses."""
    fd, tmp_name = tempfile.mkstemp(prefix=".deferred-", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(items))
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _queue_prefix(conversation_id: str) -> str:
    import hashlib  # Loads OpenSSL, 4 MB. Most calls queue nothing.

    raw_id = (conversation_id.strip() or "default").encode("utf-8", "backslashreplace")
    return f"queued-{hashlib.sha256(raw_id).hexdigest()[:32]}~"


def _pending_files(directory: Path, prefix: str) -> list[tuple[str, str, str]]:
    """The conversation's queue files as sorted (stamp, writer, name)."""
    try:
        names = os.listdir(directory)
    except OSError:
        return []
    return sorted((*n.split("~")[1:3], n) for n in names if n.startswith(prefix) and n.endswith(".json"))


def _take_file(source: Path, claimed: Path) -> list[str]:
    """Remove one queue file and return its messages, or [] when another drain has it.

    Another drain can rename this drain's claim again, and on macOS a rename and
    a rename or delete of the same file can both succeed. So the drain that
    empties the file under its lock owns the messages. Without file locks both
    the rename and the delete must succeed: on Windows two processes can each
    see one of them succeed for the same file, but never both.
    """
    locks = fcntl is not None
    try:
        os.rename(source, claimed)
        with claimed.open("r+b") as handle:
            try:
                if locks and not _try_lock(handle.fileno()):
                    return []  # The next drain removes the file.
            except OSError:
                locks = False
            data = handle.read()
            if locks:
                handle.truncate(0)
    except OSError:
        return []
    try:
        claimed.unlink()
    except OSError:
        if not locks:
            return []
    if not data:
        return []
    try:
        loaded = json.loads(data)
    except (ValueError, RecursionError):
        loaded = None
    if not isinstance(loaded, list):
        print(f"agy-hook-adapter: dropped corrupt queue file {source.name}", file=sys.stderr)
        return []
    return [str(item).strip() for item in loaded]


def _dedup_messages(messages: list[str]) -> list[str]:
    """Drop repeated messages and [diagnostic] lines an earlier message holds."""
    kept: list[str] = []
    seen = {""}
    seen_diag: set[str] = set()
    for message in messages:
        if message in seen:
            continue
        seen.add(message)
        lines = [line for line in message.splitlines() if line.strip() not in seen_diag]
        seen_diag.update(line.strip() for line in lines if line.strip().startswith("[diagnostic]"))
        text = "\n".join(lines).strip()
        if text == message or text not in seen:
            seen.add(text)
            kept.append(text)
    return kept


def _remove_stale_temps(directory: Path) -> None:
    for temp in directory.glob(".deferred-*.tmp"):
        try:
            if time.time() - temp.stat().st_mtime > _STALE_TEMP_SECONDS:
                temp.unlink()
        except OSError:
            pass


def queue_deferred_context(conversation_id: str, text: str) -> None:
    """Queue PostToolUse advisory context for delivery on the next PreInvocation."""
    global _last_stamp
    cleaned = text.strip()
    if not cleaned:
        return
    directory = _deferred_dir()
    if directory is None:
        return
    try:
        directory.mkdir(parents=True, exist_ok=True)
        with _queue_lock(directory):
            # Never repeat or step back within a process, whatever the clock does.
            _last_stamp = max(time.time_ns(), _last_stamp + 1)
            name = f"{_queue_prefix(conversation_id)}{_last_stamp:020d}~{os.getpid()}~{os.urandom(8).hex()}.json"
            _write_queue(directory / name, [cleaned])
    except OSError as exc:
        print(f"agy-hook-adapter: could not queue an advisory: {exc}", file=sys.stderr)


def drain_deferred_context(conversation_id: str) -> list[str]:
    """Remove and return queued advisory messages for *conversation_id*, oldest first."""
    legacy = _deferred_path(conversation_id)
    if legacy is None:
        return []
    directory = legacy.parent
    prefix = _queue_prefix(conversation_id)
    _remove_stale_temps(directory)
    if not legacy.is_file() and not _pending_files(directory, prefix):
        return []
    messages: list[str] = []
    with _queue_lock(directory):
        if legacy.is_file():
            messages += _take_file(legacy, directory / f"{prefix}{0:020d}~0~{os.urandom(8).hex()}.json")
        # A listing taken while a writer runs can hold its newer file and miss an
        # older one. The second listing has every file older than those in the
        # first; anything newer waits for the next drain.
        newest = {writer: stamp for stamp, writer, _ in _pending_files(directory, prefix)}
        for stamp, writer, name in _pending_files(directory, prefix):
            if stamp <= newest.get(writer, ""):
                claimed = f"{name.rpartition('~')[0]}~{os.urandom(8).hex()}.json"
                messages += _take_file(directory / name, directory / claimed)
    return _dedup_messages(messages)


def map_agy_tool_to_claude(tool_name: str, args: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """Map an Antigravity toolCall (name, args) pair to Claude (tool_name, tool_input)."""
    if tool_name == "run_command":
        return "Bash", {
            "command": str(args.get("CommandLine") or ""),
            "description": str(args.get("toolSummary") or ""),
        }
    if tool_name == "write_file":
        return "Write", {
            "file_path": str(args.get("Path") or ""),
            "content": str(args.get("Content") or ""),
        }
    if tool_name == "edit_file":
        return "Edit", {
            "file_path": str(args.get("Path") or ""),
            "old_string": str(args.get("Target") or ""),
            "new_string": str(args.get("Replacement") or ""),
        }
    if tool_name == "read_file":
        return "Read", {
            "file_path": str(args.get("Path") or ""),
        }
    if tool_name == "invoke_subagent":
        return "Agent", {
            "subagent_type": str(args.get("TypeName") or ""),
            "description": str(args.get("Role") or ""),
            "prompt": str(args.get("Prompt") or ""),
            "model": str(args.get("Model") or ""),
            "workspace": str(args.get("Workspace") or ""),
        }
    if tool_name == "run_workflow":
        return "Workflow", {
            "script": str(args.get("Script") or ""),
            "script_path": str(args.get("ScriptPath") or ""),
            "description": str(args.get("Description") or ""),
        }
    if tool_name == "swarm":
        return "Swarm", {
            "action": str(args.get("action") or ""),
            "name": str(args.get("name") or ""),
            "brief": str(args.get("brief") or ""),
            "model": str(args.get("model") or ""),
            "workspace": str(args.get("workspace") or ""),
        }
    return tool_name, copy.deepcopy(args)


def map_claude_updated_input_to_agy(
    agy_tool_name: str,
    original_args: dict[str, Any],
    updated_input: dict[str, Any],
) -> dict[str, Any]:
    """Translate a Claude PreToolUse `updatedInput` dict back to Antigravity `overwrite` args."""
    merged = copy.deepcopy(original_args)
    if agy_tool_name == "run_command":
        if "command" in updated_input:
            merged["CommandLine"] = updated_input["command"]
        return merged
    if agy_tool_name == "read_file":
        if "file_path" in updated_input:
            merged["Path"] = updated_input["file_path"]
        return merged
    if agy_tool_name == "write_file":
        if "file_path" in updated_input:
            merged["Path"] = updated_input["file_path"]
        if "content" in updated_input:
            merged["Content"] = updated_input["content"]
        return merged
    if agy_tool_name == "edit_file":
        if "file_path" in updated_input:
            merged["Path"] = updated_input["file_path"]
        if "old_string" in updated_input:
            merged["Target"] = updated_input["old_string"]
        if "new_string" in updated_input:
            merged["Replacement"] = updated_input["new_string"]
        return merged
    if agy_tool_name == "invoke_subagent":
        field_map = {
            "prompt": "Prompt",
            "subagent_type": "TypeName",
            "description": "Role",
            "model": "Model",
            "workspace": "Workspace",
        }
        for src_k, dst_k in field_map.items():
            if src_k in updated_input:
                merged[dst_k] = updated_input[src_k]
        return merged
    if agy_tool_name == "run_workflow":
        field_map = {
            "script": "Script",
            "script_path": "ScriptPath",
            "description": "Description",
        }
        for src_k, dst_k in field_map.items():
            if src_k in updated_input:
                merged[dst_k] = updated_input[src_k]
        return merged
    merged.update(updated_input)
    return merged


_LEADING_CD_RE = re.compile(
    r"""^\s*(?:set-location|sl|push-location|pushd|cd|chdir)\s+(?:-(?:literal)?path\s+)?"""
    r"""(?:'([^']+)'|"([^"]+)"|([^\s;&|]+))\s*(?:;|&&|\r?\n)""",
    re.IGNORECASE,
)


def _leading_cd_dir(payload: dict[str, Any]) -> str:
    """Return the existing directory a command's leading `Set-Location`/`cd` moves to, else ''."""
    tool_call = payload.get("toolCall")
    args = tool_call.get("args") if isinstance(tool_call, dict) else None
    command = args.get("CommandLine") if isinstance(args, dict) else None
    if not isinstance(command, str):
        return ""
    m = _LEADING_CD_RE.match(command)
    if not m:
        return ""
    path = os.path.expanduser(next(g for g in m.groups() if g))
    return path if os.path.isabs(path) and os.path.isdir(path) else ""


def normalize_agy_payload(payload: dict[str, Any], *, agy_event: str) -> dict[str, Any]:
    """Convert an Antigravity camelCase hook payload into a Claude-compatible event dict."""
    claude_event = CLAUDE_EVENT_FOR_AGY.get(agy_event, agy_event)
    normalized: dict[str, Any] = copy.deepcopy(payload)
    normalized["hook_event_name"] = claude_event
    normalized["agy_event_name"] = agy_event

    conv_id = str(payload.get("conversationId") or payload.get("session_id") or "")
    if conv_id:
        normalized["session_id"] = conv_id

    workspaces = payload.get("workspacePaths")
    cwd = ""
    if isinstance(workspaces, list) and workspaces and isinstance(workspaces[0], str):
        cwd = workspaces[0]
    elif isinstance(payload.get("cwd"), str):
        cwd = payload["cwd"]
    if not cwd:
        # No workspace attached: gates would inspect the CLI's startup folder. Use the
        # folder a leading `Set-Location`/`cd` in the command moves to, when it exists.
        cwd = _leading_cd_dir(payload)
        if cwd:
            normalized["cwd_source"] = "command"
    if cwd:
        normalized["cwd"] = cwd

    transcript = payload.get("transcriptPath") or payload.get("transcript_path")
    if isinstance(transcript, str) and transcript:
        normalized["transcript_path"] = transcript

    model_name = payload.get("modelName") or payload.get("model")
    if isinstance(model_name, str) and model_name:
        normalized["model"] = model_name

    last_input = payload.get("lastUserInput")
    if not isinstance(last_input, str):
        last_input = str(payload.get("prompt") or "")
    if agy_event in ("PreInvocation", "SessionStart"):
        normalized["prompt"] = last_input
        normalized["userMessage"] = last_input
    if agy_event == "Stop" and "continuationActive" in payload:
        normalized["stop_hook_active"] = bool(payload["continuationActive"])

    tool_call = payload.get("toolCall")
    if isinstance(tool_call, dict):
        agy_tool_name = str(tool_call.get("name") or "")
        agy_args = tool_call.get("args")
        if not isinstance(agy_args, dict):
            agy_args = tool_call.get("arguments")
        if not isinstance(agy_args, dict):
            agy_args = {}
        claude_tool, claude_input = map_agy_tool_to_claude(agy_tool_name, agy_args)
        normalized["agy_tool_name"] = agy_tool_name
        normalized["agy_tool_args"] = copy.deepcopy(agy_args)
        normalized["tool_name"] = claude_tool
        normalized["tool_input"] = claude_input
    else:
        normalized.setdefault("tool_input", {})

    if agy_event == "PostToolUse":
        raw_result = (
            payload.get("toolResult")
            or payload.get("result")
            or payload.get("toolOutput")
            or payload.get("tool_result")
        )
        err = payload.get("error")
        exit_code = payload.get("exitCode") if payload.get("exitCode") is not None else payload.get("exit_code")

        is_error = False
        output_str = ""

        if isinstance(raw_result, dict):
            output_str = str(raw_result.get("output") or raw_result.get("text") or raw_result.get("stdout") or "")
            if raw_result.get("is_error") or raw_result.get("isError"):
                is_error = True
            if exit_code is None:
                exit_code = (
                    raw_result.get("exitCode")
                    if raw_result.get("exitCode") is not None
                    else raw_result.get("exit_code")
                )
            if raw_result.get("error"):
                is_error = True
                err = raw_result.get("error")
        elif isinstance(raw_result, str):
            output_str = raw_result

        if isinstance(err, str) and err.strip():
            is_error = True
            if not output_str:
                output_str = err

        if exit_code is not None and isinstance(exit_code, (int, str)):
            try:
                if int(exit_code) != 0:
                    is_error = True
            except ValueError:
                pass

        normalized["tool_result"] = {
            "output": output_str,
            "is_error": is_error,
            "error": str(err) if err else None,
            "exit_code": exit_code,
        }

    if agy_event in ("Stop", "PostInvocation"):
        normalized.setdefault("stop_hook_active", False)
        normalized.setdefault("session_data", {})
        usage = payload.get("usageMetadata") or payload.get("usage_metadata")
        if isinstance(usage, dict):
            normalized["usage_metadata"] = usage

    return normalized


def compatibility_environment(event: dict[str, Any]) -> dict[str, str]:
    """Return inherited environment plus VexJoy/Claude compatibility variables."""
    env = dict(os.environ)
    cwd = event.get("cwd")
    session_id = event.get("session_id")
    if isinstance(cwd, str) and cwd:
        env["CLAUDE_PROJECT_DIR"] = cwd
    if isinstance(session_id, str) and session_id:
        env["CLAUDE_SESSION_ID"] = session_id
        env["ANTIGRAVITY_SESSION_ID"] = session_id
        env["ANTIGRAVITY_CONVERSATION_ID"] = session_id
    env["ANTIGRAVITY_AGENT"] = "1"
    env["VEXJOY_HOOK_RUNTIME"] = "antigravity"
    return env


def _extract_claude_fields(stdout: str) -> dict[str, Any]:
    """Extract normalized fields from a child hook's stdout (JSON or plain text)."""
    text = stdout.strip()
    if not text:
        return {}
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        return {"additional_context": text}
    if not isinstance(parsed, dict):
        return {"additional_context": text}

    inner = parsed.get("hookSpecificOutput")
    if not isinstance(inner, dict):
        inner = {}

    additional_context = str(parsed.get("additionalContext") or inner.get("additionalContext") or "").strip()
    system_message = str(parsed.get("systemMessage") or inner.get("userMessage") or "").strip()
    permission = str(parsed.get("permissionDecision") or inner.get("permissionDecision") or "").strip().lower()
    permission_reason = str(
        parsed.get("permissionDecisionReason") or inner.get("permissionDecisionReason") or ""
    ).strip()
    decision = str(parsed.get("decision") or "").strip().lower()
    reason = str(parsed.get("reason") or parsed.get("stopReason") or "").strip()
    updated_input = inner.get("updatedInput") if isinstance(inner.get("updatedInput"), dict) else None

    return {
        "additional_context": additional_context,
        "system_message": system_message,
        "permission": permission,
        "permission_reason": permission_reason,
        "decision": decision,
        "reason": reason,
        "updated_input": updated_input,
        "continue_flag": parsed.get("continue"),
    }


_EXIT1_OK_BINARIES = frozenset({"rg", "grep", "egrep", "fgrep", "diff", "cmp", "test", "["})


def _is_exit1_search_command(command: str) -> bool:
    """Return True when *command* is a search/diff/test command where exit 1 is normal."""
    if not command or not command.strip():
        return False
    sub_cmds = [part.strip() for part in re.split(r"(?:&&|\|\||[;|])", command) if part.strip()]
    if not sub_cmds:
        return False
    last = sub_cmds[-1]
    tokens = last.split()
    while tokens and "=" in tokens[0] and not tokens[0].startswith(("=", "-")):
        tokens.pop(0)
    if not tokens:
        return False
    binary = tokens[0].replace("\\", "/").rsplit("/", 1)[-1].lower().removesuffix(".exe")
    return binary in _EXIT1_OK_BINARIES


def detect_tool_failure(normalized_event: dict[str, Any]) -> tuple[bool, str]:
    """Detect tool execution failure (non-zero exit code / file error) for on_tool_error parity."""
    tool_name = str(normalized_event.get("agy_tool_name") or normalized_event.get("tool_name") or "")
    tool_result = normalized_event.get("tool_result")
    if not isinstance(tool_result, dict):
        tool_result = {}

    is_error = bool(tool_result.get("is_error"))
    err_field = tool_result.get("error")
    exit_code = tool_result.get("exit_code")
    output = str(tool_result.get("output") or "")

    if exit_code is not None:
        try:
            if int(exit_code) != 0:
                is_error = True
        except ValueError:
            pass

    # Check run_command output for exit code patterns
    if tool_name in ("run_command", "Bash"):
        m = re.search(r"(?:exited with code|exit code:?|status)\s+([1-9]\d*)", output, re.IGNORECASE)
        if m:
            is_error = True
            if exit_code is None:
                exit_code = int(m.group(1))

    if tool_name in ("run_command", "Bash") and not err_field and exit_code is not None:
        try:
            if int(exit_code) == 1:
                cmd = str((normalized_event.get("tool_input") or {}).get("command") or "")
                if _is_exit1_search_command(cmd):
                    return False, ""
        except ValueError:
            pass

    # Check file operation errors (edit_file, write_file, read_file, view_file)
    if tool_name in ("edit_file", "write_file", "read_file", "view_file", "Edit", "Write", "Read"):
        lower_out = output.lower()
        if any(
            indicator in lower_out
            for indicator in (
                "target must exactly match",
                "target does not match",
                "file not found",
                "no such file or directory",
                "permission denied",
                "failed to write",
                "failed to edit",
                "cannot open file",
            )
        ):
            is_error = True

    if not is_error and not err_field:
        return False, ""

    details: list[str] = []
    if exit_code is not None:
        details.append(f"exit code {exit_code}")
    if err_field:
        details.append(str(err_field).strip())
    elif output:
        first_line = output.strip().splitlines()[0] if output.strip() else ""
        if first_line:
            details.append(first_line[:120])

    detail_str = f" ({', '.join(details)})" if details else ""
    diagnostic = (
        f"[diagnostic] Tool '{tool_name}' execution failed{detail_str}. "
        "Review tool arguments, error diagnostics, and workspace state before proceeding."
    )
    return True, diagnostic


def translate_child_result(
    agy_event: str,
    returncode: int,
    stdout: str,
    stderr: str,
    *,
    normalized_event: dict[str, Any],
    drain_deferred: bool = False,
) -> dict[str, Any]:
    """Convert a VexJoy child hook result into Antigravity's exact stdout JSON contract."""
    conv_id = str(normalized_event.get("session_id") or "default")

    if returncode not in (0, 2):
        detail = stderr.strip() or stdout.strip() or f"child hook exited {returncode}"
        raise AdapterError(detail)

    fields = _extract_claude_fields(stdout) if returncode in (0, 2) else {}
    exit2_reason = (
        stderr.strip()
        or fields.get("permission_reason")
        or fields.get("reason")
        or stdout.strip()
        or "Blocked by VexJoy hook."
    )

    if agy_event == "PreToolUse":
        if returncode == 2 or fields.get("permission") == "deny" or fields.get("decision") == "block":
            reason = fields.get("permission_reason") or fields.get("reason") or exit2_reason
            return {"decision": "deny", "reason": reason}
        if fields.get("permission") == "ask":
            reason = fields.get("permission_reason") or fields.get("reason") or "Confirmation required."
            return {"decision": "ask", "reason": reason}
        out: dict[str, Any] = {"decision": "allow"}
        updated = fields.get("updated_input")
        if isinstance(updated, dict):
            agy_tool = str(normalized_event.get("agy_tool_name") or "")
            orig_args = normalized_event.get("agy_tool_args")
            if not isinstance(orig_args, dict):
                orig_args = {}
            out["overwrite"] = map_claude_updated_input_to_agy(agy_tool, orig_args, updated)
        advisory_parts: list[str] = []
        for key in ("system_message", "additional_context"):
            val = fields.get(key)
            if isinstance(val, str) and val and val not in advisory_parts:
                advisory_parts.append(val)
        if advisory_parts:
            queue_deferred_context(conv_id, "\n".join(advisory_parts))
        return out

    if agy_event == "PostToolUse":
        # Antigravity requires PostToolUse stdout to be `{}`. Queue any advisory text for PreInvocation.
        msg_parts = [
            p for p in (fields.get("system_message"), fields.get("additional_context")) if isinstance(p, str) and p
        ]
        if returncode == 2 and exit2_reason:
            msg_parts.append(exit2_reason)

        # on_tool_error parity: detect tool execution failure and queue diagnostic guidance
        has_failure, diagnostic = detect_tool_failure(normalized_event)
        if has_failure and diagnostic not in msg_parts:
            msg_parts.append(diagnostic)

        if msg_parts:
            queue_deferred_context(conv_id, "\n".join(msg_parts))
        return {}

    if agy_event in ("SessionStart", "PreInvocation"):
        if agy_event == "PreInvocation" and (
            returncode == 2
            or fields.get("decision") in ("block", "deny")
            or fields.get("permission") == "deny"
            or fields.get("continue_flag") is False
        ):
            block_reason = fields.get("reason") or fields.get("permission_reason") or exit2_reason
            return {
                "injectSteps": [{"errorMessage": {"userMessage": block_reason}}],
                "terminationBehavior": "terminate",
            }
        # Only now: a blocked prompt shows no messages, so they must stay queued for the next one.
        messages: list[str] = []
        if drain_deferred:
            messages.extend(drain_deferred_context(conv_id))
        for key in ("system_message", "additional_context"):
            val = fields.get(key)
            if isinstance(val, str) and val and val not in messages:
                messages.append(val)
        if not messages:
            return {}
        combined = "\n\n".join(messages)
        return {"injectSteps": [{"systemMessage": {"systemMessage": combined}}]}

    if agy_event == "PostInvocation":
        messages = []
        if drain_deferred:
            messages.extend(drain_deferred_context(conv_id))
        for key in ("system_message", "additional_context"):
            val = fields.get(key)
            if isinstance(val, str) and val and val not in messages:
                messages.append(val)
        out = {}
        if messages:
            out["injectSteps"] = [{"systemMessage": {"systemMessage": "\n\n".join(messages)}}]
        if returncode == 2 or fields.get("decision") == "block" or fields.get("permission") == "deny":
            out["terminationBehavior"] = "force_continue"
        elif fields.get("continue_flag") is False:
            out["terminationBehavior"] = "terminate"
        return out

    if agy_event == "Stop":
        if returncode == 2 or fields.get("decision") == "block" or fields.get("permission") == "deny":
            reason = fields.get("reason") or fields.get("permission_reason") or exit2_reason
            return {"decision": "continue", "reason": reason}
        return {"decision": "allow"}

    return {}


def failure_output(agy_event: str, failure_policy: str, detail: str) -> dict[str, Any]:
    """Return a safe Antigravity JSON response when the adapter or child hook errors."""
    message = f"[agy-hook-adapter] {detail}"
    if failure_policy == "open":
        if agy_event == "PreToolUse":
            return {"decision": "allow"}
        if agy_event == "Stop":
            return {"decision": "allow"}
        return {}
    # closed policy
    if agy_event == "PreToolUse":
        return {"decision": "deny", "reason": message}
    if agy_event == "Stop":
        return {"decision": "continue", "reason": message}
    if agy_event == "PostInvocation":
        return {"terminationBehavior": "terminate"}
    return {}


def run_adapter(args: argparse.Namespace, raw_input: str) -> dict[str, Any]:
    """Execute the target VexJoy hook and return an Antigravity-compliant JSON dict."""
    if not raw_input.strip():
        raw_input = "{}"
    try:
        payload = json.loads(raw_input)
    except json.JSONDecodeError as exc:
        return failure_output(args.event, args.failure_policy, f"invalid input JSON: {exc.msg}")
    if not isinstance(payload, dict):
        return failure_output(args.event, args.failure_policy, "invalid input JSON: expected an object")
    if args.timeout <= 0:
        return failure_output(args.event, args.failure_policy, "timeout must be positive")
    if not args.hook.is_file():
        # A registered hook missing on disk means the hook config is stale (often a pull
        # removed the hook before install regenerated hooks.json). It holds no decision, so
        # skip it under either policy: failing closed here blocks every tool call.
        detail = (
            f"[agy-hook-adapter] skipped {args.hook.name}: registered in hooks.json but missing on disk. "
            "Rerun install.sh in vexjoy-agent to regenerate the hook config."
        )
        sys.stderr.write(detail + "\n")
        conv_id = str(payload.get("conversationId") or payload.get("session_id") or "default")
        queue_deferred_context(conv_id, detail)
        return failure_output(args.event, "open", f"hook not found: {args.hook}")

    normalized = normalize_agy_payload(payload, agy_event=args.event)
    cwd = normalized.get("cwd") if isinstance(normalized.get("cwd"), str) and normalized.get("cwd") else os.getcwd()
    if not os.path.isdir(cwd):
        cwd = os.getcwd()

    try:
        completed = subprocess.run(
            [sys.executable, str(args.hook)],
            input=json.dumps(normalized),
            text=True,
            encoding="utf-8",
            errors="replace",
            capture_output=True,
            cwd=cwd,
            env=compatibility_environment(normalized),
            timeout=args.timeout,
            check=False,
        )
        if len(completed.stdout.encode()) > _MAX_CHILD_OUTPUT or len(completed.stderr.encode()) > _MAX_CHILD_OUTPUT:
            raise AdapterError("child hook output exceeded 1 MiB")
        return translate_child_result(
            args.event,
            completed.returncode,
            completed.stdout,
            completed.stderr,
            normalized_event=normalized,
            drain_deferred=args.drain_deferred,
        )
    except subprocess.TimeoutExpired:
        return failure_output(args.event, args.failure_policy, f"child hook timed out after {args.timeout:g}s")
    except (AdapterError, OSError, ValueError) as exc:
        return failure_output(args.event, args.failure_policy, str(exc))


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hook", type=Path, required=True)
    parser.add_argument("--event", choices=AGY_EVENTS, required=True)
    parser.add_argument("--matcher", default="*")
    parser.add_argument("--failure-policy", choices=FAILURE_POLICIES, default="open")
    parser.add_argument("--timeout", type=float, default=10.0)
    parser.add_argument(
        "--drain-deferred",
        action="store_true",
        help="Drain queued PostToolUse advisory context into injectSteps (used on the first PreInvocation hook).",
    )
    return parser


def read_input(timeout: float) -> str | None:
    """Read all of stdin, or return None when it is not closed within *timeout* seconds."""
    return read_stdin_optional(timeout)


_BYPASS_ENV = "AGY_HOOK_ADAPTER_BYPASS"


def main() -> int:
    for _stream in (sys.stdout, sys.stderr):
        if hasattr(_stream, "reconfigure"):
            try:
                _stream.reconfigure(encoding="utf-8", errors="replace")
            except (AttributeError, ValueError, OSError):
                pass
    if os.environ.get(_BYPASS_ENV) == "1":
        if "--hook" not in sys.argv and "--event" not in sys.argv:
            return 0
        args = _parser().parse_args()
        bypass_out = {"decision": "allow"} if args.event in ("PreToolUse", "Stop") else {}
        print(json.dumps(bypass_out))
        return 0
    args = _parser().parse_args()
    try:
        raw_input = read_input(args.timeout)
        if raw_input is None:
            output = failure_output(args.event, args.failure_policy, f"stdin was not closed within {args.timeout:g}s")
        else:
            output = run_adapter(args, raw_input)
    except Exception as exc:
        output = failure_output(args.event, args.failure_policy, f"unexpected adapter error: {exc}")
    print(json.dumps(output))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
