#!/usr/bin/env python3
# hook-version: 2.0.0
"""
PreToolUse Hook: Config Protection (ADR-115)

Blocks Write/Edit/MultiEdit calls that target linter and formatter config files.
Claude tends to weaken linter rules rather than fixing the underlying source code.
This hook intercepts those attempts and redirects the agent to fix the source instead.

Protected set: ESLint (12 variants), Prettier (10), Biome (2), Ruff (2),
               Shell/Style/Markdown (7), golangci-lint (4), setup.cfg — 38 files total.

Outputs JSON permissionDecision:deny to block. Exit 0 always.
Entire main() wrapped in try/except to fail OPEN.
Bypass: CONFIG_PROTECTION_BYPASS=1 (session env or session grant; lib/bypass.py).
Performance: <50ms (no subprocess, pure set lookup).
"""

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
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "lib"))
from bypass import bypass_hint, bypass_source
from hook_utils import deny_tool_use, get_tool_input, hook_error, record_governance
from stdin_timeout import read_stdin

_BYPASS_ENV = "CONFIG_PROTECTION_BYPASS"
_ALLOW_MEMORY_ENV = "VEXJOY_ALLOW_MEMORY_WRITE"
_ALLOW_RUNTIME_SKILL_ENV = "VEXJOY_ALLOW_RUNTIME_SKILL_EDIT"

# Maximum stdin size before we block rather than parse (truncation safety).
_MAX_STDIN_BYTES = 1 * 1024 * 1024  # 1 MB

# Protected config file basenames — exact match only (not path prefix).
_PROTECTED_CONFIGS: frozenset[str] = frozenset(
    [
        # ESLint — legacy formats
        ".eslintrc",
        ".eslintrc.js",
        ".eslintrc.cjs",
        ".eslintrc.json",
        ".eslintrc.yml",
        ".eslintrc.yaml",
        # ESLint — v9 flat config
        "eslint.config.js",
        "eslint.config.mjs",
        "eslint.config.cjs",
        "eslint.config.ts",
        "eslint.config.mts",
        "eslint.config.cts",
        # Prettier
        ".prettierrc",
        ".prettierrc.js",
        ".prettierrc.cjs",
        ".prettierrc.mjs",
        ".prettierrc.json",
        ".prettierrc.yml",
        ".prettierrc.yaml",
        "prettier.config.js",
        "prettier.config.cjs",
        "prettier.config.mjs",
        # Biome
        "biome.json",
        "biome.jsonc",
        # Ruff (Python) — pyproject.toml intentionally excluded
        ".ruff.toml",
        "ruff.toml",
        # Shell / Style / Markdown
        ".shellcheckrc",
        ".stylelintrc",
        ".stylelintrc.json",
        ".stylelintrc.yml",
        ".markdownlint.json",
        ".markdownlint.yaml",
        ".markdownlintrc",
        # Go linters
        ".golangci.yml",
        ".golangci.yaml",
        ".golangci.json",
        ".golangci.toml",
        # Python (beyond Ruff)
        "setup.cfg",
    ]
)


def _is_protected(file_path: str) -> bool:
    """Return True if the basename of file_path is in the protected set."""
    return Path(file_path).name in _PROTECTED_CONFIGS


def _is_auto_memory_file(file_path: str) -> bool:
    """Return True if file_path targets a Claude project auto-memory markdown file."""
    norm = file_path.replace("\\", "/").lower()
    return "/.claude/projects/" in norm and "/memory/" in norm and norm.endswith(".md")


def _is_copy_mode_runtime_skill(file_path: str) -> bool:
    """Return True when editing a copied runtime skill under ~/.claude/skills/ or ~/.gemini/config/skills/."""
    norm = file_path.replace("\\", "/").lower()
    if "/.claude/skills/" not in norm and "/.gemini/config/skills/" not in norm:
        return False
    for ledger in (
        Path.home() / ".claude" / "vexjoy" / "ledger.json",
        Path.home() / ".gemini" / "vexjoy" / "ledger.json",
    ):
        if not ledger.is_file():
            continue
        try:
            data = json.loads(ledger.read_text(encoding="utf-8"))
            if isinstance(data, dict) and data.get("mode") == "copy":
                return True
        except (OSError, ValueError):
            continue
    return False


def _block_reason(file_path: str, tool_name: str, reason: str, sub_rule: str, event: dict | None = None) -> None:
    """Emit JSON permissionDecision:deny with governance telemetry and exit 0."""
    print(f"[config-protection] BLOCKED ({sub_rule}): {file_path}", file=sys.stderr)
    record_governance(
        "policy_violation",
        hook_name="pretool-config-protection",
        tool_name=tool_name,
        hook_phase="pre",
        severity="high",
        blocked=True,
        event=event,
        sub_rule=sub_rule,
    )
    deny_tool_use("PreToolUse", reason + "\n" + bypass_hint(_BYPASS_ENV, bash=False))
    sys.exit(0)


def _block(file_path: str, tool_name: str = "Write") -> None:
    """Emit JSON permissionDecision:deny and exit 0."""
    print(
        f"[config-protection] BLOCKED: Modifying linter/formatter config: {file_path}\n"
        "[config-protection] Fix the source code to satisfy the linter rather than weakening the config.\n"
        "[config-protection] To allow a legitimate config change: set CONFIG_PROTECTION_BYPASS=1",
        file=sys.stderr,
    )
    record_governance(
        "policy_violation",
        hook_name="pretool-config-protection",
        tool_name=tool_name,
        hook_phase="pre",
        severity="high",
        blocked=True,
    )
    deny_tool_use(
        "PreToolUse",
        f"Modifying linter/formatter config '{Path(file_path).name}' is blocked. "
        "Fix the source code to satisfy the linter rather than weakening the config. "
        "For a legitimate config change: " + bypass_hint(_BYPASS_ENV, bash=False),
    )
    sys.exit(0)


def main() -> None:
    debug = os.environ.get("CLAUDE_HOOKS_DEBUG")

    if os.environ.get(_BYPASS_ENV) == "1":
        if debug:
            print("[config-protection] Bypassed via CONFIG_PROTECTION_BYPASS=1", file=sys.stderr)
        sys.exit(0)

    raw = read_stdin(timeout=2)

    # Truncation safety: oversized payloads are blocked rather than parsed.
    if len(raw.encode("utf-8", errors="replace")) > _MAX_STDIN_BYTES:
        print(
            "[config-protection] BLOCKED: stdin payload exceeds 1 MB limit -- cannot safely parse.",
            file=sys.stderr,
        )
        deny_tool_use("PreToolUse", "stdin payload exceeds 1 MB limit -- cannot safely parse.")
        sys.exit(0)

    try:
        event = json.loads(raw)
    except (json.JSONDecodeError, ValueError):
        sys.exit(0)

    if not isinstance(event, dict):
        sys.exit(0)

    # Session grant (env exits above; no Bash command to carry an inline prefix).
    via = bypass_source(_BYPASS_ENV, session_id=event.get("session_id"))
    if via:
        if debug:
            print(f"[config-protection] Bypassed via CONFIG_PROTECTION_BYPASS=1 ({via})", file=sys.stderr)
        record_governance(
            "hook_bypass",
            hook_name="pretool-config-protection",
            tool_name=str(event.get("tool_name") or ""),
            hook_phase="pre",
            severity="medium",
            blocked=False,
            event=event,
            sub_rule=via,
        )
        sys.exit(0)

    tool_name = event.get("tool_name") or event.get("tool", "")
    if tool_name not in ("Write", "Edit", "MultiEdit"):
        sys.exit(0)

    # A malformed tool_input (null, a list, a number) reads as {} instead of crashing.
    tool_input = get_tool_input(event)

    # Write and Edit carry one top-level file_path. MultiEdit carries a top-level
    # file_path too, and some payloads put a file_path on each entry of "edits".
    # Check every place a path can sit.
    candidates = [tool_input.get("file_path")]
    edits = tool_input.get("edits")
    if tool_name == "MultiEdit" and isinstance(edits, list):
        candidates.extend(edit.get("file_path") for edit in edits if isinstance(edit, dict))

    for file_path in candidates:
        if not isinstance(file_path, str) or not file_path:
            continue
        if _is_protected(file_path):
            if debug:
                print(f"[config-protection] {tool_name} hit on protected file: {file_path}", file=sys.stderr)
            _block(file_path, tool_name)
        if _is_auto_memory_file(file_path) and os.environ.get(_ALLOW_MEMORY_ENV) != "1":
            _block_reason(
                file_path,
                tool_name,
                f"Writing to project auto-memory '{Path(file_path).name}' is blocked unless explicitly "
                f"requested by the user. Set {_ALLOW_MEMORY_ENV}=1 when authorized.",
                sub_rule="auto-memory-guard",
                event=event,
            )
        if _is_copy_mode_runtime_skill(file_path) and os.environ.get(_ALLOW_RUNTIME_SKILL_ENV) != "1":
            _block_reason(
                file_path,
                tool_name,
                f"Direct edits to copied runtime skill '{file_path}' will drift and be overwritten on sync. "
                "Edit the skill in its source git repository and run vexinstall sync instead "
                f"(or set {_ALLOW_RUNTIME_SKILL_ENV}=1 to override).",
                sub_rule="runtime-skill-drift-guard",
                event=event,
            )

    sys.exit(0)


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise  # Let sys.exit(0) propagate normally
    except Exception as e:
        hook_error("pretool-config-protection", e)
