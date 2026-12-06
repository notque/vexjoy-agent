#!/usr/bin/env python3
# hook-version: 1.1.0
"""PreToolUse:Bash,Edit,Write Hook: Routing Gate

Ensures Gemini models and other agents emit the 4-Phase Classification
and ROUTING banner before invoking execution or mutating tools.

Allows read-only inspection (Read, read-only bash) so agents can examine
the codebase to formulate their route. Subagent dispatches (invoke_subagent,
Workflow) immediately satisfy routing.
"""

from __future__ import annotations

import sys  # vexjoy-pyguard

if sys.version_info < (3, 10):  # vexjoy-pyguard gate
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
    sys.exit(2)

import json
import os
import re
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "lib"))
from git_cmd import split_shell_tokens
from hook_utils import deny_tool_use, empty_output, hook_error, record_governance
from stdin_timeout import read_stdin

EVENT_NAME = "PreToolUse"
_BYPASS_ENV = "ROUTING_GATE_BYPASS"

_SAFE_ID_RE = re.compile(r"[^A-Za-z0-9._-]+")

# Whitelist of read-only root binaries
_READ_ONLY_BINARIES = frozenset(
    {
        "cat",
        "head",
        "tail",
        "grep",
        "rg",
        "find",
        "ls",
        "pwd",
        "which",
        "echo",
        "file",
        "wc",
        "stat",
        "readlink",
        "basename",
        "dirname",
        "true",
    }
)

_ROUTING_HELPER_SCRIPTS = frozenset(
    {
        "get-routing-manifest.sh",
        "pre-route.py",
        "detect-workflow-capability.py",
        "discover-agy-models.py",
        "jev-route.py",
        "print-route-rules.py",
        "d-preflight.py",
        "jev-intent-align.py",
        "build-dispatch.py",
    }
)

_GIT_READ_SUBCOMMANDS = frozenset(
    {
        "status",
        "diff",
        "log",
        "show",
        "branch",
        "rev-parse",
        "config",
        "remote",
        "ls-files",
        "describe",
    }
)

_GIT_MUTATING_TOKENS = frozenset(
    {
        "commit",
        "push",
        "merge",
        "rebase",
        "cherry-pick",
        "reset",
        "checkout",
        "switch",
        "tag",
        "clean",
        "stash",
        "apply",
        "revert",
    }
)


_FIND_MUTATING_FLAGS = frozenset(
    {
        "-delete",
        "-exec",
        "-execdir",
        "-ok",
        "-okdir",
        "-fprint",
        "-fprint0",
        "-fprintf",
        "-fls",
    }
)

_GIT_CONFIG_READ_FLAGS = frozenset({"--get", "--list", "-l", "--get-all", "--get-regexp"})
_GIT_CONFIG_SAFE_MODIFIERS = frozenset(
    {
        "--local",
        "--global",
        "--system",
        "--worktree",
        "--show-origin",
        "--show-scope",
        "--name-only",
        "--null",
        "-z",
        "--includes",
        "--no-includes",
        "--bool",
        "--int",
        "--path",
    }
)
_GIT_CONFIG_VALUE_MODIFIERS = frozenset({"-f", "--file", "--default", "--type"})


def _is_read_only_git_config(args: list[str]) -> bool:
    """True only when `git config` performs a read-only query without mutating flags."""
    has_read_flag = False
    i = 0
    while i < len(args):
        tok = args[i]
        if tok == "--":
            break
        if tok in _GIT_CONFIG_READ_FLAGS:
            has_read_flag = True
            i += 1
            continue
        if tok in _GIT_CONFIG_SAFE_MODIFIERS or tok.startswith(("--type=", "--default=", "--file=")):
            i += 1
            continue
        if tok in _GIT_CONFIG_VALUE_MODIFIERS:
            i += 2
            continue
        if tok.startswith("-"):
            return False
        i += 1
    return has_read_flag


def _state_dir() -> Path:
    env_dir = os.environ.get("VEXJOY_ROUTING_STATE_DIR")
    if env_dir:
        return Path(env_dir)
    uid = os.getuid() if hasattr(os, "getuid") else "user"
    return Path(tempfile.gettempdir()) / f"vexjoy-routing-state-{uid}"


def _state_path(session_id: str) -> Path:
    safe_id = _SAFE_ID_RE.sub("_", session_id.strip() or "default")[:80]
    return _state_dir() / f"routing-state-{safe_id}.json"


def load_routing_state(session_id: str) -> dict:
    path = _state_path(session_id)
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return data
    except (OSError, json.JSONDecodeError):
        pass
    return {}


def mark_session_routed(session_id: str) -> None:
    path = _state_path(session_id)
    tmp_path: str | None = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(path.parent, 0o700)
        data = load_routing_state(session_id)
        data["routed"] = True
        data["timestamp"] = time.time()
        fd, tmp_path = tempfile.mkstemp(prefix=".routing-state-", suffix=".tmp", dir=str(path.parent))
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(data, ensure_ascii=False))
        os.replace(tmp_path, path)
        tmp_path = None
    except OSError:
        if tmp_path:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


def is_read_only_command(cmd_str: str) -> bool:
    """Return True if the command is purely inspection/read-only."""
    if not cmd_str or not cmd_str.strip():
        return True

    # Reject commands containing redirections or command/process substitutions
    if re.search(r"(?:>|>>|\|\s*tee\b)", cmd_str) or "$(" in cmd_str or "`" in cmd_str or "<(" in cmd_str:
        return False

    # Check command pipelines or chains
    sub_cmds = re.split(r"[;&|]+", cmd_str)
    for sub in sub_cmds:
        sub = sub.strip()
        if not sub:
            continue
        try:
            tokens = split_shell_tokens(sub, strict=True)
        except ValueError:
            return False

        if not tokens:
            continue

        bin_name = tokens[0].replace("\\", "/").rsplit("/", 1)[-1].lower().removesuffix(".exe")

        if bin_name == "git":
            if len(tokens) < 2:
                continue
            subcmd = tokens[1]
            if subcmd in _GIT_MUTATING_TOKENS:
                return False
            if subcmd not in _GIT_READ_SUBCOMMANDS:
                return False
            if subcmd == "config" and not _is_read_only_git_config(tokens[2:]):
                return False
            continue

        if bin_name == "find":
            if any(tok in _FIND_MUTATING_FLAGS for tok in tokens[1:]):
                return False
            continue

        if bin_name in _READ_ONLY_BINARIES:
            continue

        if bin_name == "agy" and len(tokens) >= 2 and tokens[1] in ("models", "agents"):
            continue

        if bin_name in ("bash", "sh", "python3", "python") and len(tokens) >= 2 and not tokens[1].startswith("-"):
            script_base = tokens[1].replace("\\", "/").rsplit("/", 1)[-1]
            if script_base in _ROUTING_HELPER_SCRIPTS:
                continue

        # Any non-whitelisted binary is considered modifying/execution
        return False

    return True


def check_transcript_for_routing(session_id: str, event: dict | None = None) -> bool:
    """Check Antigravity conversation transcript for turn-1 routing banner."""
    event_tp = ""
    if isinstance(event, dict):
        event_tp = str(event.get("transcript_path") or event.get("transcriptPath") or "").strip()

    if (not session_id or session_id == "default") and not event_tp:
        return False

    candidate_paths: list[Path] = []
    if event_tp:
        candidate_paths.append(Path(event_tp))

    app_data = os.environ.get("ANTIGRAVITY_APP_DATA_DIR", "").strip()
    if app_data and session_id and session_id != "default":
        candidate_paths.append(
            Path(app_data) / "brain" / session_id / ".system_generated" / "logs" / "transcript.jsonl"
        )

    for subdir in ("antigravity-cli", "antigravity", "antigravity-ide"):
        base = Path.home() / ".gemini" / subdir / "brain"
        if session_id and session_id != "default":
            candidate_paths.append(base / session_id / ".system_generated" / "logs" / "transcript.jsonl")
        candidate_paths.append(base / ".system_generated" / "logs" / "transcript.jsonl")

    brain_env = os.environ.get("ANTIGRAVITY_BRAIN_DIR", "").strip()
    if brain_env:
        bp = Path(brain_env)
        if session_id and session_id != "default":
            candidate_paths.append(bp / session_id / ".system_generated" / "logs" / "transcript.jsonl")
        candidate_paths.append(bp / ".system_generated" / "logs" / "transcript.jsonl")

    transcript_file: Path | None = None
    for p in candidate_paths:
        if p.is_file():
            transcript_file = p
            break

    if not transcript_file:
        return False

    try:
        lines = transcript_file.read_text(encoding="utf-8").splitlines()
        # Scan backward from the end
        user_input_idx = -1
        for idx in range(len(lines) - 1, -1, -1):
            line = lines[idx].strip()
            if not line:
                continue
            try:
                step = json.loads(line)
            except json.JSONDecodeError:
                continue
            if step.get("source") in ("USER_EXPLICIT", "USER") and step.get("type") == "USER_INPUT":
                user_input_idx = idx
                break

        # Check all MODEL steps after the last user input
        start_scan = user_input_idx if user_input_idx >= 0 else 0
        for idx in range(start_scan, len(lines)):
            line = lines[idx].strip()
            if not line:
                continue
            try:
                step = json.loads(line)
            except json.JSONDecodeError:
                continue
            if step.get("source") == "MODEL":
                content = str(step.get("content") or "")
                if (
                    "ROUTING:" in content
                    or "ROUTING (/d):" in content
                    or "Classification: Trivial" in content
                    or "===================================================================" in content
                    or "[do-route]" in content
                ):
                    return True
                # If tool calls include invoke_subagent, run_workflow, or swarm
                tool_calls = step.get("tool_calls")
                if isinstance(tool_calls, list):
                    for tc in tool_calls:
                        if isinstance(tc, dict) and tc.get("name") in ("invoke_subagent", "run_workflow", "swarm"):
                            return True
    except OSError:
        pass

    return False


def main() -> None:
    if os.environ.get(_BYPASS_ENV) == "1":
        empty_output(EVENT_NAME).print_and_exit()

    # Provider guard: routing mandate is AGY/Gemini-only.
    # outside the routing mandate (AGY/Gemini only); skip enforcement
    if not _is_agy_session():
        empty_output(EVENT_NAME).print_and_exit()

    raw = read_stdin()
    if not raw:
        empty_output(EVENT_NAME).print_and_exit()

    try:
        event = json.loads(raw)
    except json.JSONDecodeError as exc:
        hook_error("pretool-routing-gate", exc)
        empty_output(EVENT_NAME).print_and_exit()

    session_id = str(event.get("session_id") or event.get("conversationId") or "default")
    tool_name = str(event.get("tool_name") or event.get("agy_tool_name") or "")
    tool_input = event.get("tool_input") or event.get("agy_tool_args") or {}

    # Agent dispatches always satisfy routing requirements
    if tool_name in ("Agent", "invoke_subagent", "Workflow", "run_workflow", "swarm", "Swarm"):
        mark_session_routed(session_id)
        empty_output(EVENT_NAME).print_and_exit()

    # Read-only file inspection is always allowed
    if tool_name in ("Read", "read_file"):
        empty_output(EVENT_NAME).print_and_exit()

    # Bash / run_command inspection is allowed if read-only
    if tool_name in ("Bash", "run_command"):
        cmd = str(tool_input.get("command") or tool_input.get("CommandLine") or "")
        if is_read_only_command(cmd):
            empty_output(EVENT_NAME).print_and_exit()

    # Here we have a mutating tool (Edit, Write, or modifying Bash command)
    state = load_routing_state(session_id)

    # If state already marked routed, allow immediately
    if state.get("routed") is True:
        empty_output(EVENT_NAME).print_and_exit()

    # Fall back to state-file-only check: if state is not explicitly marked non-trivial,
    # allow tool use so sessions without an unrouted state record are not falsely denied
    # when transcript is missing.
    if state.get("non_trivial") is not True:
        empty_output(EVENT_NAME).print_and_exit()

    # Check live transcript for turn-1 banner
    if check_transcript_for_routing(session_id, event=event):
        mark_session_routed(session_id)
        empty_output(EVENT_NAME).print_and_exit()

    # Block tool use
    record_governance(
        "policy_violation",
        hook_name="pretool-routing-gate",
        tool_name=tool_name,
        hook_phase="pre",
        severity="medium",
        blocked=True,
        event=event,
    )
    reason = (
        "BLOCKED by VexJoy Routing Gate: Task is unrouted. "
        "You must output the /do CLASSIFY and ROUTING banner in Turn 1 before calling execution tools. "
        "Emit the routing decision first."
    )
    deny_tool_use(EVENT_NAME, reason)


# Note: Relies on environment variables (HARNESS, AGY_SESSION, ANTIGRAVITY_BRAIN_DIR).
# Environment variable spoofing is a known limitation in un-sandboxed environments;
# this hook trusts the execution environment to provide authentic signals.
def _is_agy_session() -> bool:
    """True when running under Antigravity / Gemini harness env vars."""
    if (
        os.environ.get("VEXJOY_HOOK_RUNTIME", "").lower() == "antigravity"
        or os.environ.get("ANTIGRAVITY_AGENT", "") == "1"
        or bool(os.environ.get("ANTIGRAVITY_APP_DATA_DIR", ""))
        or bool(os.environ.get("ANTIGRAVITY_CONVERSATION_ID", ""))
        or os.environ.get("HARNESS", "").lower() == "agy"
        or os.environ.get("AGY_SESSION", "") == "1"
        or bool(os.environ.get("ANTIGRAVITY_BRAIN_DIR", ""))
    ):
        return True
    if os.environ.get("CLAUDECODE") == "1":
        return False
    return False


if __name__ == "__main__":
    main()
