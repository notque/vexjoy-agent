#!/usr/bin/env python3
"""Detect the running harness from environment variables (env proxy).

Emits JSON: {"harness": "claude-code|antigravity|codex|factory|reasonix|unknown",
             "workflow_capable": bool}

Anthropic's native ``Workflow`` tool (deterministic JS orchestration) is
Claude Code-only, and Antigravity CLI (``agy``) provides the native Python
``run_workflow`` tool (plus ``/teamwork`` subagent orchestration).
``workflow_capable`` is the env-derived proxy ``harness in WORKFLOW_CAPABLE`` —
currently ``{"claude-code", "antigravity"}``. The toolkit's prose pipelines run
on every harness when the native path is unavailable.

PROXY, NOT AUTHORITY. A subprocess cannot introspect the session's tool list,
only the environment. So this script answers "which harness am I in?" and the
orchestrator LLM adds the authoritative gate: "is the `Workflow` or
`run_workflow` tool actually in my tool list?". Both must be true to take the
native path. See adr/harness-conditional-workflow-dispatch.md (R1).

Detection markers (distinctive entrypoint/session/home vars — never generic
API-key vars like GEMINI_API_KEY, which are commonly set under any harness):
  antigravity : ANTIGRAVITY_AGENT, ANTIGRAVITY_APP_DATA_DIR,
                ANTIGRAVITY_CONVERSATION_ID, ANTIGRAVITY_CLI,
                ANTIGRAVITY_SESSION_ID (or ``_`` basename ``agy``/``antigravity``)
  claude-code : CLAUDECODE, CLAUDE_CODE_ENTRYPOINT, CLAUDE_CODE_SESSION_ID
  codex       : CODEX_HOME, CODEX_HOOKS_DIR
  factory     : FACTORY_SESSION_ID, FACTORY_HOME, DROID_SESSION_ID, DROID_HOME
  reasonix    : (no env marker) — keyed off the ``_`` invocation var, since
                reasonix sets no session/home var and spawns hooks with the
                ambient env inherited (src/hooks.ts:206-212).
Env-marker detection extended with factory, antigravity, + the Claude Code session markers.

Pure stdlib. Exit 0 always. Never raises.

Usage:
    python3 scripts/detect-workflow-capability.py            # JSON to stdout
    python3 scripts/detect-workflow-capability.py --harness  # bare harness id
"""

from __future__ import annotations

import json
import os
import sys

HARNESSES = ("claude-code", "antigravity", "codex", "factory", "reasonix", "unknown")

# Single source of truth for native-Workflow availability. Add a harness here
# the day it ships the native Workflow tool; the docstring and tests pin against
# this set so a one-line change flips the contract.
WORKFLOW_CAPABLE: frozenset[str] = frozenset({"claude-code", "antigravity"})

# Marker var -> harness. Live Antigravity session markers (ANTIGRAVITY_AGENT,
# ANTIGRAVITY_APP_DATA_DIR, ANTIGRAVITY_CONVERSATION_ID) are checked first so an
# `agy` process spawned from a shell that inherited CLAUDECODE=1 still resolves
# to antigravity unless CLAUDE_CODE_SESSION_ID is set without ANTIGRAVITY_AGENT.
_PRIMARY_AGY_MARKERS = ("ANTIGRAVITY_AGENT", "ANTIGRAVITY_APP_DATA_DIR", "ANTIGRAVITY_CONVERSATION_ID")
_MARKERS: list[tuple[str, tuple[str, ...]]] = [
    ("claude-code", ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_SESSION_ID")),
    (
        "antigravity",
        (
            "ANTIGRAVITY_AGENT",
            "ANTIGRAVITY_CLI",
            "ANTIGRAVITY_SESSION_ID",
            "ANTIGRAVITY_APP_DATA_DIR",
            "ANTIGRAVITY_CONVERSATION_ID",
        ),
    ),
    ("codex", ("CODEX_THREAD_ID", "CODEX_SESSION_ID", "CODEX_HOME", "CODEX_HOOKS_DIR")),
    ("factory", ("FACTORY_SESSION_ID", "FACTORY_HOME", "DROID_SESSION_ID", "DROID_HOME")),
]


def detect_harness(env: dict | None) -> str:
    """Return the harness id implied by ``env``. Never raises.

    A marker counts as present when its value is truthy (set and non-empty).
    Returns "unknown" when no distinctive marker is present.
    """
    try:
        if not env:
            return "unknown"
        if any(env.get(k) for k in _PRIMARY_AGY_MARKERS) and (
            env.get("ANTIGRAVITY_AGENT") or not env.get("CLAUDE_CODE_SESSION_ID")
        ):
            return "antigravity"
        for harness, keys in _MARKERS:
            for key in keys:
                if env.get(key):
                    return harness
        invoked_base = os.path.basename(env.get("_", "")).lower()
        if invoked_base in ("agy", "antigravity", "antigravity-cli"):
            return "antigravity"
        # Reasonix exposes no distinctive env marker. Fall back to the ``_``
        # invocation var (path of the invoking binary). Match on basename so
        # unrelated parent paths like ``/Users/reasonix-fan/bin/python3`` do
        # not false-positive while wrapper scripts ``reasonix``/``Reasonix``/
        # ``reasonix-dev`` still match.
        if "reasonix" in invoked_base:
            return "reasonix"
    except Exception:
        return "unknown"
    return "unknown"


def workflow_capable(harness: str) -> bool:
    """Env-derived proxy for native Workflow availability."""
    return harness in WORKFLOW_CAPABLE


def main(argv: list[str]) -> int:
    harness = detect_harness(dict(os.environ))
    if "--harness" in argv:
        print(harness)
        return 0
    print(json.dumps({"harness": harness, "workflow_capable": workflow_capable(harness)}))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except Exception:
        # Exit-0 contract: a detection signal never blocks the orchestrator.
        print(json.dumps({"harness": "unknown", "workflow_capable": False}))
        sys.exit(0)
