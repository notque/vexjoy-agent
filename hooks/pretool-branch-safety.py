#!/usr/bin/env python3
# hook-version: 1.0.2
"""
PreToolUse:Bash Hook: Branch Safety Gate

Blocks git commit commands when the current working branch is main or master.
Forces agents to create a feature branch before committing.

This is a HARD GATE — exits 0 with JSON permissionDecision:deny to block the Bash tool.

Detection logic:
- Tool is Bash
- Command contains 'git commit'
- Current branch is 'main' or 'master' (checked via git branch --show-current)

Allow-through conditions:
- Tool is not Bash
- Command does not contain 'git commit'
- Current branch is NOT main or master
- BRANCH_SAFETY_BYPASS=1 (session env, inline commit prefix, or session grant; lib/bypass.py)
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
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "lib"))
from bypass import bypass_hint, bypass_source, gated_by_regex, inline_bypass_check
from git_cmd import GIT_COMMIT_RE, clean_git_env, extract_commit_cwds, normalize_bash_path, repo_allows_direct_main
from hook_utils import deny_tool_use, get_tool_input, hook_error, record_governance
from stdin_timeout import read_stdin

_BYPASS_ENV = "BRANCH_SAFETY_BYPASS"
_PROTECTED_BRANCHES = {"main", "master"}


def _extract_effective_cwd(command: str, default_cwd: str | None) -> str | None:
    """Backwards-compatible wrapper returning the first `git commit` target cwd."""
    cwds = extract_commit_cwds(command, default_cwd)
    if cwds:
        return cwds[0]
    return normalize_bash_path(default_cwd) if default_cwd else default_cwd


def _current_branch(cwd: str | None) -> str | None:
    """Return the current git branch name, or None on error."""
    try:
        result = subprocess.run(
            ["git", "branch", "--show-current"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
            cwd=cwd or None,
            env=clean_git_env(),
        )
        if result.returncode == 0:
            return result.stdout.strip()
    except (subprocess.TimeoutExpired, OSError):
        pass
    return None


def _repo_toplevel(cwd: str | None) -> str | None:
    """Return the git repository top-level directory, or None on error."""
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
            cwd=cwd or None,
            env=clean_git_env(),
        )
        if result.returncode == 0:
            return result.stdout.strip() or None
    except (subprocess.TimeoutExpired, OSError):
        pass
    return None


def main() -> None:
    debug = os.environ.get("CLAUDE_HOOKS_DEBUG")

    raw = read_stdin(timeout=2)
    try:
        event = json.loads(raw)
    except (json.JSONDecodeError, ValueError):
        sys.exit(0)

    # tool_name filter removed — matcher "Bash" in settings.json prevents
    # this hook from spawning for non-Bash tools.

    command = get_tool_input(event).get("command", "")
    if not GIT_COMMIT_RE.search(command):
        sys.exit(0)

    # Bypass: session env, inline prefix on every gated commit, or a session grant.
    gated = gated_by_regex(GIT_COMMIT_RE)
    via = bypass_source(_BYPASS_ENV, command, gated, session_id=event.get("session_id"))
    if via:
        if debug:
            print(f"[branch-safety] Bypassed via BRANCH_SAFETY_BYPASS=1 ({via})", file=sys.stderr)
        if via != "env":
            record_governance(
                "hook_bypass",
                hook_name="pretool-branch-safety",
                tool_name="Bash",
                hook_phase="pre",
                severity="medium",
                blocked=False,
                event=event,
                command=command,
                sub_rule=via,
            )
        sys.exit(0)

    default_cwd = event.get("cwd") or os.environ.get("CLAUDE_PROJECT_DIR")
    cwds = extract_commit_cwds(command, default_cwd)
    if not cwds:
        cwds = [normalize_bash_path(default_cwd) if default_cwd else default_cwd]

    seen_cwds: set[str | None] = set()
    for cwd in cwds:
        if cwd in seen_cwds:
            continue
        seen_cwds.add(cwd)

        if repo_allows_direct_main(_repo_toplevel(cwd)):
            if debug:
                print(
                    f"[branch-safety] Direct main commits explicitly enabled for repo ({cwd}) — allowing through",
                    file=sys.stderr,
                )
            continue
        branch = _current_branch(cwd)

        if debug:
            print(f"[branch-safety] git commit detected, cwd={cwd!r}, branch={branch!r}", file=sys.stderr)

        if branch is None:
            # Cannot determine branch — fail open rather than block valid work.
            if debug:
                print("[branch-safety] Could not determine branch — allowing through", file=sys.stderr)
            continue

        if branch in _PROTECTED_BRANCHES:
            print(
                f"[branch-safety] BLOCKED: Cannot commit directly to {branch}. Create a feature branch first.",
                file=sys.stderr,
            )
            print("[fix-with-skill] pr-workflow", file=sys.stderr)
            record_governance(
                "policy_violation",
                hook_name="pretool-branch-safety",
                tool_name="Bash",
                hook_phase="pre",
                severity="high",
                blocked=True,
                event=event,
                command=command,
            )
            reason = (
                f"Cannot commit directly to {branch}. Create a feature branch first. "
                "If the repo has .vexjoy-queue.json, land that branch with merge-queue.py. "
                "[fix-with-skill] pr-workflow\nCall the Skill tool with `pr-workflow`.\n"
                + bypass_hint(_BYPASS_ENV, bash=True)
            )
            why_not = inline_bypass_check(command, _BYPASS_ENV, gated)[1]
            if why_not:
                reason += "\n" + why_not
            deny_tool_use("PreToolUse", reason)
            sys.exit(0)

        if debug:
            print(f"[branch-safety] Branch {branch!r} is not protected — allowing through", file=sys.stderr)

    sys.exit(0)


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise  # Let sys.exit(0) propagate normally
    except Exception as e:
        hook_error("pretool-branch-safety", e)
    finally:
        sys.exit(0)
