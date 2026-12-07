#!/usr/bin/env python3
# hook-version: 1.0.2
"""
PreToolUse Hook: Prompt Injection Scanner (self-filters to Write and Edit)

Scans content written to agent context files for LLM-level prompt injection
patterns: instruction overrides, role hijacking, prompt extraction, fake
message boundaries, and invisible Unicode characters.

ADVISORY ONLY — outputs warnings via additionalContext, never blocks (exit 0).
Files that legitimately discuss injection (security docs, this ADR, test
fixtures) would be blocked by a hard gate. The goal is awareness, not prevention.

Scope: Only fires on files targeting agent context paths — skills, agents,
hooks, task plans, handoff files, ADRs, and AGENTS.md or CLAUDE.md files.

Performance target: <50ms. Compiled regex patterns loaded at module level.

ADR: adr/070-prompt-injection-defense-layer.md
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

import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "lib"))

from hook_utils import context_output, empty_output, hook_error
from injection_patterns import scan_content as _scan_patterns
from stdin_timeout import read_stdin

EVENT_NAME = "PreToolUse"

# ═══════════════════════════════════════════════════════════════
# CONTEXT PATH PATTERNS — only scan files that enter agent context
# ═══════════════════════════════════════════════════════════════

_CONTEXT_PATH_PATTERNS: list[re.Pattern[str]] = [
    re.compile(r"/agents/[^/]+\.md$"),
    re.compile(r"/skills/(?:[^/]+/)?[^/]+/SKILL\.md$"),
    re.compile(r"/hooks/[^/]+\.py$"),
    re.compile(r"/commands/[^/]+/SKILL\.md$"),
    re.compile(r"/adr/[^/]+\.md$"),
    re.compile(r"AGENTS\.md$"),
    re.compile(r"CLAUDE\.md$"),
    re.compile(r"task_plan\.md$"),
    re.compile(r"HANDOFF\.json$"),
    re.compile(r"\.continue-here\.md$"),
]


_SELF_EXCLUDE_PATTERNS: list[re.Pattern[str]] = [
    re.compile(r"pretool-prompt-injection-scanner\.py$"),
    re.compile(r"/adr/070-prompt-injection-defense-layer\.md$"),
]


def _is_context_file(file_path: str) -> bool:
    """Check if the file path targets an agent context file (excluding self)."""
    norm_path = file_path.replace("\\", "/")
    if any(p.search(norm_path) for p in _SELF_EXCLUDE_PATTERNS):
        return False
    return any(p.search(norm_path) for p in _CONTEXT_PATH_PATTERNS)


# ═══════════════════════════════════════════════════════════════
# SCANNING
# ═══════════════════════════════════════════════════════════════


def _scan_content(content: str, file_path: str) -> list[str]:
    """Scan content for injection patterns. Returns list of warning strings."""
    findings = _scan_patterns(content, source_label=file_path)
    warnings = []
    for f in findings:
        if f["category"] == "invisible-unicode":
            warnings.append(
                f"[INJECTION-WARN] Invisible Unicode in {f['location']}\n"
                f"  Category: {f['category']}\n"
                f"  Pattern: {f['snippet']}\n"
                f"  Risk: {f['risk']}\n"
                f"  Action: Review this content before it enters agent context"
            )
        else:
            warnings.append(
                f"[INJECTION-WARN] Potential prompt injection in {f['location']}\n"
                f"  Category: {f['category']}\n"
                f"  Pattern: {f['snippet']}\n"
                f"  Risk: {f['risk']}\n"
                f"  Action: Review this content before it enters agent context"
            )
    return warnings


# ═══════════════════════════════════════════════════════════════
# MAIN
# ═══════════════════════════════════════════════════════════════


_BYPASS_ENV = "PRETOOL_PROMPT_INJECTION_SCANNER_BYPASS"


def main() -> None:
    if os.environ.get(_BYPASS_ENV) == "1":
        if os.environ.get("CLAUDE_HOOKS_DEBUG"):
            print(
                "[pretool-prompt-injection-scanner] Bypassed via PRETOOL_PROMPT_INJECTION_SCANNER_BYPASS=1",
                file=sys.stderr,
            )
        sys.exit(0)

    debug = os.environ.get("CLAUDE_HOOKS_DEBUG")

    raw = read_stdin(timeout=2)  # Must be under settings.json 3s external timeout
    if not raw:
        empty_output(EVENT_NAME).print_and_exit()

    try:
        event = json.loads(raw)
    except (json.JSONDecodeError, ValueError) as e:
        print(f"[injection-scanner] JSON parse failed: {e}", file=sys.stderr)
        empty_output(EVENT_NAME).print_and_exit()

    # tool_name filter removed — matcher "Write|Edit" in settings.json prevents
    # this hook from spawning for non-matching tools.
    tool = event.get("tool_name") or event.get("tool", "")
    tool_input = event.get("tool_input", event.get("input", {}))
    if not isinstance(tool_input, dict):
        empty_output(EVENT_NAME).print_and_exit()
    file_path = tool_input.get("file_path", "")

    # Extract content to scan (Write, Edit, MultiEdit)
    warnings: list[str] = []
    if tool == "MultiEdit":
        edits = tool_input.get("edits", [])
        if not isinstance(edits, list):
            empty_output(EVENT_NAME).print_and_exit()
        for edit in edits:
            if not isinstance(edit, dict):
                continue
            edit_path = edit.get("file_path") or file_path
            if not isinstance(edit_path, str) or not edit_path or not _is_context_file(edit_path):
                continue
            edit_content = edit.get("new_string", "")
            if isinstance(edit_content, str) and edit_content:
                warnings.extend(_scan_content(edit_content, edit_path))
    else:
        if not isinstance(file_path, str) or not file_path or not _is_context_file(file_path):
            empty_output(EVENT_NAME).print_and_exit()
        content = ""
        if tool == "Write":
            content = tool_input.get("content", "")
        elif tool == "Edit":
            # Scan new_string — the content being written into the file
            content = tool_input.get("new_string", "")
        if not isinstance(content, str) or not content:
            empty_output(EVENT_NAME).print_and_exit()
        warnings = _scan_content(content, file_path)

    if not warnings:
        if debug:
            print(f"[injection-scanner] Clean: {file_path}", file=sys.stderr)
        empty_output(EVENT_NAME).print_and_exit()

    # Format advisory output
    header = f"[injection-scanner] {len(warnings)} potential injection pattern(s) detected:"
    full_output = header + "\n\n" + "\n\n".join(warnings)

    if debug:
        print(
            f"[injection-scanner] {len(warnings)} warnings for {file_path}",
            file=sys.stderr,
        )

    context_output(EVENT_NAME, full_output).print_and_exit()


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception as e:
        # Fail OPEN — advisory hook must never crash the session
        hook_error("pretool-prompt-injection-scanner", e)
        sys.exit(0)
