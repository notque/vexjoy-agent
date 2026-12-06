#!/usr/bin/env python3
# hook-version: 4.0.1
"""
UserPromptSubmit hook -- pre-run jev-route.py on a /d invocation and inject
JEV_RESULT before the model generates a single token.

A skill instruction to "run the route script first" depends on the model
choosing to comply. This hook runs the script before the model has a choice.

This hook detects a raw ``/d ...`` invocation at UserPromptSubmit (the
earliest hook point in the turn, before /d's own instructions are read),
runs ``scripts/jev-route.py`` itself, and injects the resulting JSON as
additionalContext. JEV_RESULT holds the deterministic part of the route: the
safety force route (pr-workflow, security) when pre-route.py matches one, the
Jev attachment evidence, and the project facts. The session model picks the
agent, skill, and pipeline itself in Phase 1 of skills/meta/d/SKILL.md.

Honest limit, not overclaimed: this is real, mechanical enforcement for a
detected, on-time /d invocation -- the guard and the Jev attachment call
happen outside the model's control, deterministically, before generation
starts. It is NOT 100%% immunity: an invocation shape the regex below does
not recognize, or a hook failure/timeout, silently falls through to Phase 1's
own prose-driven script call -- this hook fails open in every failure mode,
it never blocks the prompt. See docs/injected-context-contracts.md's
``[jev-route-injector]`` entry for the full contract.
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
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "lib"))

from hook_utils import context_output, empty_output, hook_error
from stdin_timeout import read_stdin

EVENT_NAME = "UserPromptSubmit"

# Matches a /d invocation at the start of the prompt: "/d", "/d <request>",
# "/d\n<request>". \b after "d" prevents matching "/do" or "/design" etc.
DETECT_PATTERN = re.compile(r"^\s*/d\b\s*", re.IGNORECASE)

# A Vercel attempt gets four seconds. Three attempts plus two maximum
# Retry-After delays (5s each) take at most 22s, leaving two seconds for Python
# startup, JSON work, and process teardown under the host's 26s hook timeout.
JEV_ROUTE_ATTEMPT_TIMEOUT_SECONDS = 4
JEV_ROUTE_TIMEOUT_SECONDS = 24

_MODEL_ROUTING_STATE_DIR_ENV = "VEXJOY_MODEL_ROUTING_STATE_DIR"
_DEFAULT_MODEL_ROUTING_STATE_DIR = "/tmp/vexjoy-model-routing-state"
_JEV_ROUTE_STATE_DIR_ENV = "VEXJOY_JEV_ROUTE_STATE_DIR"


def _safe_session_id(session_id: str | None) -> str:
    sid = session_id.strip() if isinstance(session_id, str) and session_id.strip() else "nosession"
    return "".join(c if c.isalnum() or c in "-_" else "_" for c in sid)[:64] or "nosession"


def _is_antigravity_env() -> bool:
    """True when Antigravity harness environment variables are present."""
    return (
        os.environ.get("ANTIGRAVITY_AGENT", "") == "1"
        or os.environ.get("VEXJOY_HOOK_RUNTIME", "").strip().lower() == "antigravity"
        or bool(os.environ.get("ANTIGRAVITY_APP_DATA_DIR", ""))
        or bool(os.environ.get("ANTIGRAVITY_CONVERSATION_ID", ""))
        or bool(os.environ.get("ANTIGRAVITY_SESSION_ID", ""))
        or bool(os.environ.get("AGY_SESSION_ID", ""))
        or os.environ.get("HARNESS", "").strip().lower() == "agy"
        or os.environ.get("AGY_SESSION", "") == "1"
        or bool(os.environ.get("ANTIGRAVITY_BRAIN_DIR", ""))
    )


def _detect_provider() -> str:
    """Infer target provider lane from hook runtime environment."""
    if _is_antigravity_env():
        return "antigravity"
    if os.environ.get("CODEX_SESSION_ID") or os.environ.get("CODEX_THREAD_ID"):
        return "openai"
    return "anthropic"


def _resolve_session_id(event: dict) -> str:
    """Resolve session/conversation identifier from event payload or Antigravity env."""
    if isinstance(event, dict):
        for key in ("session_id", "conversationId"):
            val = event.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
    env_cid = os.environ.get("ANTIGRAVITY_CONVERSATION_ID", "").strip()
    if env_cid:
        return env_cid
    return ""


def _jev_route_state_dir() -> Path:
    override = os.environ.get(_JEV_ROUTE_STATE_DIR_ENV, "").strip()
    if override:
        return Path(override)
    uid = os.getuid() if hasattr(os, "getuid") else "user"
    return Path(tempfile.gettempdir()) / f"vexjoy-jev-route-state-{uid}"


def _jev_route_state_path(session_id: str) -> Path:
    return _jev_route_state_dir() / f"jev-route-state-{_safe_session_id(session_id)}.json"


def _load_jev_route_state(session_id: str) -> dict:
    path = _jev_route_state_path(session_id)
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return data
    except (OSError, json.JSONDecodeError, ValueError):
        pass
    return {}


def _save_jev_route_state(session_id: str, state: dict) -> None:
    path = _jev_route_state_path(session_id)
    tmp_path: str | None = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(path.parent, 0o700)
        fd, tmp_path = tempfile.mkstemp(prefix=".jev-route-state-", suffix=".tmp", dir=str(path.parent))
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


def _read_previous_human_message(session_id: str, current_prompt: str = "") -> str | None:
    """Read prior turn's ``last_human_message`` read-only from model-routing turn state."""
    if not session_id or not session_id.strip():
        return None
    override = os.environ.get(_MODEL_ROUTING_STATE_DIR_ENV, "").strip()
    state_dir = Path(override) if override else Path(_DEFAULT_MODEL_ROUTING_STATE_DIR)
    state_path = state_dir / f"turn-state-{_safe_session_id(session_id)}.json"
    try:
        if not state_path.is_file():
            return None
        data = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    if current_prompt:
        cur_hash = hashlib.sha256(current_prompt.encode("utf-8", errors="replace")).hexdigest()[:16]
        if data.get("last_request_hash") == cur_hash:
            prev = data.get("previous_human_message")
            return prev.strip() if isinstance(prev, str) and prev.strip() else None
    last_msg = data.get("last_human_message")
    return last_msg.strip() if isinstance(last_msg, str) and last_msg.strip() else None


def extract_prompt(event: dict) -> str:
    """Extract the raw user prompt text.

    Defensive multi-field lookup: this repo's own UserPromptSubmit hooks
    disagree with each other on the field name (``prompt`` top-level in most,
    ``tool_input.prompt`` in codex-auto-review.py, ``userMessage`` in
    pipeline-context-detector.py) -- rather than picking one and silently
    breaking on a schema this hook wasn't tested against, check all three in
    priority order. Top-level ``prompt`` first: majority convention among the
    actively-maintained hooks in this repo.
    """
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


def extract_request_text(prompt: str) -> str | None:
    """Return the request text after ``/d``, or None if not a /d invocation."""
    m = DETECT_PATTERN.match(prompt)
    if not m:
        return None
    return prompt[m.end() :].strip()


def run_jev_route(
    request_text: str,
    session_id: str = "",
    cwd: str = "",
    *,
    raw_prompt: str = "",
) -> dict | None:
    """Run jev-route.py directly (list-argv subprocess -- no shell, so no
    quoting risk from ``request_text``, which travels in a temp file).

    Returns the parsed JEV_RESULT dict, or None on any failure -- every
    failure path here means "fail open," not "block."

    ``session_id`` reaches the call log through ``JEV_SESSION_ID``, so spend can
    be read per session. ``cwd`` is the repository the request is about; the
    router detects its languages and frameworks from marker files and sends
    them as state facts.
    """
    script = Path(__file__).resolve().parent.parent / "scripts" / "jev-route.py"
    if not script.is_file():
        return None
    previous_request = _read_previous_human_message(session_id, current_prompt=raw_prompt)
    # The prompt goes in a private temp file, not argv: argv is readable by every
    # local user in `ps`, and a prompt can hold a pasted secret or start with "-".
    tmp_path: str | None = None
    prev_tmp_path: str | None = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", suffix=".txt", delete=False, encoding="utf-8") as tmp:
            tmp.write(request_text)
            tmp_path = tmp.name
        if previous_request:
            with tempfile.NamedTemporaryFile(mode="w", suffix=".txt", delete=False, encoding="utf-8") as prev_tmp:
                prev_tmp.write(previous_request)
                prev_tmp_path = prev_tmp.name
        argv = [
            sys.executable,
            str(script),
            "--request-file",
            tmp_path,
            "--json-compact",
            "--with-model-routing",
            "--provider",
            _detect_provider(),
            "--timeout",
            str(JEV_ROUTE_ATTEMPT_TIMEOUT_SECONDS),
        ]
        if prev_tmp_path:
            argv.extend(["--previous-request-file", prev_tmp_path])
        if cwd:
            argv.extend(["--cwd", cwd])
        proc = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            timeout=JEV_ROUTE_TIMEOUT_SECONDS,
            check=False,
            env={**os.environ, "JEV_SESSION_ID": session_id} if session_id else None,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    finally:
        for path_str in (tmp_path, prev_tmp_path):
            if path_str:
                try:
                    Path(path_str).unlink(missing_ok=True)
                except OSError:
                    pass
    if proc.returncode != 0:
        return None
    try:
        result = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return None
    return result if isinstance(result, dict) else None


def build_injection(jev_result: dict) -> str:
    """Build the additionalContext string from JEV_RESULT."""
    return (
        "[jev-route-injector] JEV_RESULT precomputed by this hook before your first token this "
        "turn -- do NOT run scripts/jev-route.py again for this request; skills/meta/d/SKILL.md "
        "Phase 1 gates on this being present. It holds the safety force route, the attachment evidence, "
        "and the project facts. It does NOT pick the agent, skill, or pipeline: you pick them in Phase 1 "
        "with the /do rules, then run scripts/jev-route.py --finalize. Phase 2 still requires you to write "
        "PROPOSED_INTENT and run scripts/jev-intent-align.py on that text before any routing banner or "
        "dispatch. JEV_RESULT = "
        f"{json.dumps(jev_result)}"
    )


_BYPASS_ENV = "JEV_ROUTE_INJECTOR_USERPROMPT_BYPASS"


def main() -> None:
    if os.environ.get(_BYPASS_ENV) == "1":
        if os.environ.get("CLAUDE_HOOKS_DEBUG"):
            print(
                "[jev-route-injector-userprompt] Bypassed via JEV_ROUTE_INJECTOR_USERPROMPT_BYPASS=1", file=sys.stderr
            )
        sys.exit(0)

    raw = read_stdin(timeout=5)
    if not raw or not raw.strip():
        empty_output(EVENT_NAME).print_and_exit()
        return

    try:
        event = json.loads(raw)
    except json.JSONDecodeError:
        empty_output(EVENT_NAME).print_and_exit()
        return

    prompt = extract_prompt(event)
    if not prompt:
        empty_output(EVENT_NAME).print_and_exit()
        return

    request_text = extract_request_text(prompt)
    if request_text is None or not request_text:
        # Not a /d invocation, or /d with no request text to classify.
        empty_output(EVENT_NAME).print_and_exit()
        return

    is_agy = _is_antigravity_env()
    session_id = _resolve_session_id(event)
    prompt_hash = hashlib.sha256(prompt.encode("utf-8", errors="replace")).hexdigest()[:16]

    # PreInvocation fires before every model step in Antigravity with the same
    # lastUserInput. Deduplicate per distinct user prompt in Antigravity only;
    # Claude Code UserPromptSubmit fires once per human turn.
    if is_agy:
        existing_state = _load_jev_route_state(session_id)
        if existing_state.get("prompt_hash") == prompt_hash:
            empty_output(EVENT_NAME).print_and_exit()
            return

    cwd = event.get("cwd") if isinstance(event, dict) else ""
    jev_result = run_jev_route(
        request_text,
        session_id,
        cwd if isinstance(cwd, str) else "",
        raw_prompt=prompt,
    )
    if jev_result is None:
        # Fail open: Phase 1's own prose-driven script call is the fallback,
        # unchanged from before this hook existed.
        empty_output(EVENT_NAME).print_and_exit()
        return

    if is_agy:
        _save_jev_route_state(
            session_id,
            {
                "session_id": session_id,
                "prompt_hash": prompt_hash,
                "timestamp": time.time(),
            },
        )

    context_output(EVENT_NAME, build_injection(jev_result)).print_and_exit()


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        hook_error("jev-route-injector-userprompt", exc)
    finally:
        sys.exit(0)
