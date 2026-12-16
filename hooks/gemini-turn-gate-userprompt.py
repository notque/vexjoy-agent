#!/usr/bin/env python3
# hook-version: 1.4.0
"""PreInvocation / UserPromptSubmit Hook: Gemini Turn Gate

Detects the first user prompt of a session, evaluates task complexity,
initializes session-level routing state, and injects a Turn-1 routing
directive for Gemini models before execution begins. Subsequent messages
in the same session are skipped once session routing state exists.
"""

from __future__ import annotations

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
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "lib"))
from hook_utils import context_output, empty_output, hook_error
from stdin_timeout import read_stdin

EVENT_NAME = "UserPromptSubmit"
_BYPASS_ENV = "GEMINI_TURN_GATE_BYPASS"

# Artifact review approvals and plan approval notifications
APPROVAL_PATTERN = re.compile(
    r"(?:^|\n)\s*(?:>\s*)?(?:\[Approved\]|/artifact\b)",
    re.IGNORECASE,
)

# Trivial conversational / continuation phrases and affirmations
CONTINUATION_PATTERN = re.compile(
    r"^\s*(?:yes|no|y|n|ok|okay|proceed|continue|approved?|go ahead|looks good|lgtm|thanks|thank you)\b",
    re.IGNORECASE,
)
TRIVIAL_COMMAND_PATTERN = re.compile(
    r"^\s*/(?:help|clear|exit|quit|compact)\b",
    re.IGNORECASE,
)
DIRECT_ANSWER_PATTERN = re.compile(
    r"\b(?:only\s+answer\s+directly|answer\s+directly)\b",
    re.IGNORECASE,
)

_SAFE_ID_RE = re.compile(r"[^A-Za-z0-9._-]+")


def _state_dir() -> Path:
    env_dir = os.environ.get("VEXJOY_ROUTING_STATE_DIR")
    if env_dir:
        return Path(env_dir)
    uid = os.getuid() if hasattr(os, "getuid") else "user"
    return Path(tempfile.gettempdir()) / f"vexjoy-routing-state-{uid}"


def _state_path(session_id: str) -> Path:
    safe_id = _SAFE_ID_RE.sub("_", session_id.strip() or "default")[:80]
    return _state_dir() / f"routing-state-{safe_id}.json"


def extract_prompt_text(event: dict) -> str:
    """Extract raw user prompt text from diverse harness event shapes."""
    if not isinstance(event, dict):
        return ""
    for key in ("prompt", "message", "userMessage"):
        val = event.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    tool_input = event.get("tool_input")
    if isinstance(tool_input, dict):
        val = tool_input.get("prompt")
        if isinstance(val, str) and val.strip():
            return val.strip()
    return ""


def save_routing_state(session_id: str, state: dict) -> None:
    """Atomically record routing state for the active turn."""
    path = _state_path(session_id)
    tmp_path: str | None = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(path.parent, 0o700)
        fd, tmp_path = tempfile.mkstemp(prefix=".routing-state-", suffix=".tmp", dir=str(path.parent))
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(state, ensure_ascii=False))
        os.replace(tmp_path, path)
        tmp_path = None
    except OSError:
        if tmp_path is not None:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
        pass


def is_non_trivial_task(prompt: str) -> bool:
    """Classify if the prompt is an actionable engineering or analysis task."""
    if not prompt:
        return False
    if APPROVAL_PATTERN.search(prompt):
        return False
    if CONTINUATION_PATTERN.match(prompt):
        return False
    if TRIVIAL_COMMAND_PATTERN.match(prompt):
        return False
    if DIRECT_ANSWER_PATTERN.search(prompt):
        return False
    # Explicit routing triggers or multi-word requests are non-trivial
    if prompt.startswith(
        ("/do", "/d", "/plan", "/goal", "/teamwork", "/swarm", "/boost", "/run-workflow", "/grill-me")
    ):
        return True
    # If the prompt contains action words, code references, or is >= 4 words
    words = prompt.split()
    if len(words) >= 4:
        return True
    return False


_CLAUDE_MODEL_RE = re.compile(
    r"\b(?:claude|anthropic|sonnet|haiku|opus|fable)\b",
    re.IGNORECASE,
)
_D_INVOCATION_RE = re.compile(r"^\s*/d(?:\s|$)", re.IGNORECASE)


def _is_antigravity_env() -> bool:
    """True when Antigravity harness environment variables are present."""
    return (
        os.environ.get("ANTIGRAVITY_AGENT", "") == "1"
        or os.environ.get("VEXJOY_HOOK_RUNTIME", "").lower() == "antigravity"
        or bool(os.environ.get("ANTIGRAVITY_APP_DATA_DIR", ""))
        or bool(os.environ.get("ANTIGRAVITY_CONVERSATION_ID", ""))
        or os.environ.get("HARNESS", "").lower() == "agy"
        or os.environ.get("AGY_SESSION", "") == "1"
        or bool(os.environ.get("ANTIGRAVITY_BRAIN_DIR", ""))
    )


def _is_claude_code_session() -> bool:
    """True inside Claude Code (CLAUDECODE=1) unless an Antigravity signal is set.

    Claude Code's UserPromptSubmit event carries no model field and
    ANTHROPIC_MODEL is often unset, so the model check alone let this
    Gemini-only mandate reach Claude sessions, which take routing from
    skills/meta/do/SKILL.md instead.
    """
    if _is_antigravity_env():
        return False
    return os.environ.get("CLAUDECODE", "") == "1"


def main() -> None:
    if os.environ.get(_BYPASS_ENV) == "1":
        return

    raw = read_stdin()
    if not raw:
        empty_output(EVENT_NAME).print_and_exit()
        return

    try:
        event = json.loads(raw)
    except json.JSONDecodeError as exc:
        hook_error(EVENT_NAME, f"invalid input JSON: {exc}")
        return

    # Skip injection for genuine Claude Code sessions; Antigravity supports Claude models too.
    is_agy = _is_antigravity_env()
    model = str(event.get("model") or os.environ.get("ANTHROPIC_MODEL") or os.environ.get("CLAUDE_MODEL") or "")
    if _is_claude_code_session() or (not is_agy and _CLAUDE_MODEL_RE.search(model)):
        empty_output(EVENT_NAME).print_and_exit()
        return

    session_id = str(
        event.get("session_id")
        or event.get("conversationId")
        or os.environ.get("ANTIGRAVITY_CONVERSATION_ID")
        or "default"
    )
    prompt = extract_prompt_text(event)

    if not prompt:
        empty_output(EVENT_NAME).print_and_exit()
        return

    prompt_hash = hashlib.sha256(prompt.encode("utf-8", errors="replace")).hexdigest()[:16]
    existing_state = None
    state_file = _state_path(session_id)
    if state_file.is_file():
        try:
            loaded = json.loads(state_file.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                existing_state = loaded
        except (OSError, ValueError):
            pass

    # PreInvocation fires before every model step in Antigravity and on every
    # subsequent user turn. Emit the Turn-1 directive only on the first message
    # of a session; once routing state exists for this session_id, stay silent
    # and never reset routed back to False.
    if existing_state is not None:
        empty_output(EVENT_NAME).print_and_exit()
        return

    non_trivial = is_non_trivial_task(prompt)
    state = {
        "session_id": session_id,
        "prompt": prompt[:200],
        "prompt_hash": prompt_hash,
        "routed": not non_trivial,
        "non_trivial": non_trivial,
        "timestamp": time.time(),
    }
    save_routing_state(session_id, state)

    if non_trivial:
        if _D_INVOCATION_RE.match(prompt):
            directive = (
                "[VEXJOY ROUTING MANDATE] /d runs in the main loop by default. "
                "In Turn 1, run the /d Phase 1-2 routing and alignment scripts and emit the Phase 3 "
                "ROUTING (/d): banner (or Classification: Trivial in Phase 1T) before mutating tools. "
                'Execute in-thread via build-dispatch.py (provider="google"); dispatch via '
                "invoke_subagent or run_workflow only when a /d dispatch_reason pays, and never "
                "collapse multiple planned subagents into a single monolithic subagent dispatch. "
                "Do not defer routing to post-execution."
            )
        else:
            directive = (
                "[VEXJOY ROUTING MANDATE] Non-trivial task. In Turn 1, show the classification and ROUTING banner "
                "before execution tools. Trivial and Simple: load the skill and run in the main thread. "
                'Medium, or when dispatch pays (fan-out, ~5+ files, read-only gather): invoke_subagent (Model="inherit", '
                'Workspace="inherit"). Complex or worktree isolation: dispatch every planned subagent '
                '(invoke_subagent with Model="inherit", Workspace="branch" or "share", or run_workflow); '
                "never collapse multiple planned subagents into a single monolithic subagent dispatch. "
                "Do not defer routing to post-execution."
            )
        out = context_output(EVENT_NAME, directive)
        sys.stdout.write(out.to_json())
    else:
        empty_output(EVENT_NAME).print_and_exit()


if __name__ == "__main__":
    main()
