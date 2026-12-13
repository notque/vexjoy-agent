#!/usr/bin/env python3
# hook-version: 1.0.1
"""PreToolUse:Agent gate — deny when a medium/complex dispatch drops a handoff block.

Fires on every Agent dispatch. When ``tool_input.prompt`` opens with a
``[do-route]`` marker at ``complexity=medium`` or ``complexity=complex``, the
prompt must carry the three blocks a complete handoff needs:

- ``**Request (verbatim):**``
- ``**Acceptance criteria:**``
- ``## Repo state``

Missing any block denies the dispatch (``permissionDecision: deny``) naming the
gap and the fix: re-run ``scripts/build-dispatch.py`` and paste its output
verbatim. No marker, or ``trivial``/``simple``, stays silent.

Modes (env):

- Default (``DISPATCH_SPEC_GATE_MODE=deny``) — ``permissionDecision: deny``
  with governance telemetry.
- ``DISPATCH_SPEC_GATE_MODE=warn`` — downgrades missing-block enforcement to
  advisory ``additionalContext`` with the same reason.
- ``DISPATCH_SPEC_GATE_BYPASS=1`` — disables the gate (session env or session grant; lib/bypass.py).

Budget: string checks only, no I/O, exit 0 on every path, under 50 ms on the
silent path. stdin is read through ``lib/stdin_timeout`` (2 s bound, about
1 ms to import). ``hook_utils`` imports lazily on the emit path only; its
module-level imports cost about 50 ms.

Defect this guards (scripts/routing-ab-results/handoff-context-v2/VERDICT.md):
the router hand-assembled the Agent prompt and dropped the repo-state block.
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
import sys

_BYPASS_ENV = "DISPATCH_SPEC_GATE_BYPASS"
EVENT_NAME = "PreToolUse"
MARKER = "[do-route]"
GATED_COMPLEXITY = ("medium", "complex")
_DISALLOWED_EFFORTS = frozenset({"xhigh", "max"})
_EFFORT_OVERRIDE_ENV = "VEXJOY_ALLOW_HIGH_EFFORT"
REQUIRED_BLOCKS = (
    "**Request (verbatim):**",
    "**Acceptance criteria:**",
    "## Repo state",
)
FIX = (
    "Re-run `python3 scripts/build-dispatch.py --json '<routing decision>'` "
    "and paste its output verbatim as the Agent prompt. "
    "Do not hand-assemble the dispatch."
)


def marker_complexity(prompt: str) -> str:
    """Return the complexity token from the first-line marker, or ''."""
    head = prompt.lstrip()
    if not head.startswith(MARKER):
        return ""
    first_line = head.split("\n", 1)[0]
    for token in first_line.split():
        if token.startswith("complexity="):
            return token[len("complexity=") :].lower()
    return ""


def missing_blocks(prompt: str) -> list[str]:
    """Return the required block labels absent from ``prompt``."""
    return [block for block in REQUIRED_BLOCKS if block not in prompt]


def build_reason(complexity: str, missing: list[str]) -> str:
    names = ", ".join(f"`{block}`" for block in missing)
    return (
        f"[dispatch-spec-gate] complexity={complexity} dispatch is missing "
        f"{len(missing)} handoff block(s): {names}. {FIX}"
    )


def emit(reason: str, *, force_deny: bool = False, event: dict | None = None, sub_rule: str = "") -> None:
    """Print the warn or deny payload. Lazy import keeps the silent path fast."""
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "lib"))
    from bypass import bypass_hint
    from hook_utils import context_output, deny_tool_use, record_governance

    reason += "\n" + bypass_hint(_BYPASS_ENV, bash=False)
    mode = os.environ.get("DISPATCH_SPEC_GATE_MODE", "deny").strip().lower()
    if force_deny or mode != "warn":
        record_governance(
            "policy_violation",
            hook_name="pretool-dispatch-spec-gate",
            tool_name="Agent",
            hook_phase="pre",
            severity="medium",
            blocked=True,
            event=event,
            sub_rule=sub_rule or "dispatch-spec",
        )
        deny_tool_use(EVENT_NAME, reason)
        return
    context_output(EVENT_NAME, reason).print_and_exit()


def _marker_disallowed_effort(prompt: str) -> str | None:
    """Return disallowed effort ('xhigh'/'max') from [do-route] marker tokens, or None."""
    head = prompt.lstrip()
    if not head.startswith(MARKER):
        return None
    first_line = head.split("\n", 1)[0]
    for token in first_line.split():
        low = token.lower()
        if low.startswith("effort="):
            val = low[len("effort=") :]
            if val in _DISALLOWED_EFFORTS:
                return val
        elif low.startswith("model="):
            val = low[len("model=") :]
            for suffix in _DISALLOWED_EFFORTS:
                if val.endswith(f"-{suffix}"):
                    return suffix
    return None


def _check_effort_cap(tool_input: dict, prompt: str, event: dict) -> None:
    """Deny Agent dispatches requesting xhigh/max effort without explicit override."""
    raw_effort = tool_input.get("effort")
    effort = raw_effort.strip().lower() if isinstance(raw_effort, str) else ""
    if effort in _DISALLOWED_EFFORTS:
        effort_label = raw_effort.strip() if isinstance(raw_effort, str) else effort
    else:
        marker_effort = _marker_disallowed_effort(prompt)
        if not marker_effort:
            return
        effort_label = marker_effort
    if os.environ.get(_EFFORT_OVERRIDE_ENV) == "1" or "[effort-override" in prompt.lower():
        return
    reason = (
        f"[dispatch-spec-gate] Agent dispatch requested effort={effort_label!r}. "
        "Default worker effort is 'medium' (escalate to 'high' only after a check fails). "
        "Re-dispatch with effort='medium', or pass [effort-override: <reason>] in the prompt / "
        f"enable {_EFFORT_OVERRIDE_ENV} in the environment when explicitly approved."
    )
    emit(reason, force_deny=True, event=event, sub_rule="effort-cap")
    sys.exit(0)


def _granted(event: dict) -> bool:
    """True when this session holds a live grant (env exits earlier in main)."""
    try:
        from bypass import bypass_source

        via = bypass_source(_BYPASS_ENV, session_id=event.get("session_id"))
    except Exception:
        return False
    if via and os.environ.get("CLAUDE_HOOKS_DEBUG"):
        print(f"[dispatch-spec-gate] Bypassed via {_BYPASS_ENV}=1 ({via})", file=sys.stderr)
    return bool(via)


def main() -> None:
    if os.environ.get(_BYPASS_ENV) == "1":
        return
    try:
        # Bounded read (about 1 ms to import): a pipe that never closes must not
        # hang the dispatch. A missing lib or a timeout stays silent, like bad JSON.
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "lib"))
        from stdin_timeout import read_stdin

        event = json.loads(read_stdin(timeout=2))
    except Exception:
        return
    if not isinstance(event, dict) or event.get("tool_name") != "Agent":
        return
    if _granted(event):
        return
    tool_input = event.get("tool_input")
    if not isinstance(tool_input, dict):
        return
    prompt = tool_input.get("prompt")
    if not isinstance(prompt, str):
        prompt = ""
    _check_effort_cap(tool_input, prompt, event)
    if not prompt:
        return
    complexity = marker_complexity(prompt)
    if complexity not in GATED_COMPLEXITY:
        return
    missing = missing_blocks(prompt)
    if not missing:
        return
    emit(build_reason(complexity, missing), event=event)


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        pass
    except Exception:
        pass
    finally:
        sys.exit(0)
