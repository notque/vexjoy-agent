#!/usr/bin/env python3
# hook-version: 1.0.0
"""
PostToolUse:Bash Hook: Scope Claims Check

After a Bash command, compares the worktree's changed files with the scope
claims recorded by ``scripts/scope-claims.py``. A file changed outside every
claim of this worktree, or inside another holder's claim, is reported once per
change. This is how a single-pass Python or shell refactor script stays
inside a ``--strict-scope`` boundary: the script may touch many files, and
anything it touched outside the claim surfaces right after it runs.

Fast path: walks up from cwd for ``.git`` with plain file reads (no git
process) and exits unless this worktree holds a live claim. Only then does it
run one ``git --no-optional-locks status --porcelain -z``.

Advisory by default (additionalContext + telemetry), reported once per file
modification. A claim made with ``--enforce`` adds ``decision: block`` on every
Bash call until the violation is resolved, so the reason reaches the model as a
blocking message; the command has already run, so nothing is reverted, and
this hook never restores, reverts, or deletes any file.

Telemetry: one ``reconcile`` line in the ledger's ``events.jsonl`` per check
(counts, elapsed_ms, reason codes) and a ``scope_claims_violation``
governance event per report. Fails open on any internal error.
Bypass: POSTTOOL_SCOPE_CLAIMS_CHECK_BYPASS=1.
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
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "lib"))
from stdin_timeout import read_stdin

HOOK_NAME = "posttool-scope-claims-check"
_BYPASS_ENV = "POSTTOOL_SCOPE_CLAIMS_CHECK_BYPASS"
_MAX_LISTED = 15
_GIT_TIMEOUT_S = 2.0


def _ledger_has_claim_files(cwd: str) -> bool:
    """Cheap existence check with ``os.path`` only: no pathlib, no git process.

    Walks up from ``cwd`` to ``.git``, follows a linked worktree's ``gitdir``
    and ``commondir`` pointers, and reports whether the shared ledger holds
    any claim file. False means no claim can apply, so the hook exits.
    """
    current = os.path.abspath(cwd)
    while True:
        dotgit = os.path.join(current, ".git")
        if os.path.isdir(dotgit):
            common = dotgit
            break
        if os.path.isfile(dotgit):
            try:
                with open(dotgit, encoding="utf-8", errors="replace") as handle:
                    text = handle.read().strip()
            except OSError:
                return False
            if not text.startswith("gitdir:"):
                return False
            gitdir = os.path.join(current, text.split(":", 1)[1].strip())
            common = gitdir
            try:
                with open(os.path.join(gitdir, "commondir"), encoding="utf-8", errors="replace") as handle:
                    common = os.path.join(gitdir, handle.read().strip())
            except OSError:
                pass
            break
        parent = os.path.dirname(current)
        if parent == current:
            return False
        current = parent
    try:
        with os.scandir(os.path.join(common, "vexjoy-scope-claims")) as entries:
            return any(entry.name.startswith("claim-") for entry in entries)
    except OSError:
        return False


def _reported_state_path(ledger, toplevel):
    import hashlib

    digest = hashlib.sha1(str(toplevel).encode("utf-8")).hexdigest()[:12]
    return ledger / f"reported-{digest}.json"


def _load_reported(path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _new_findings(result: dict, changed: dict, reported: dict) -> tuple[list[str], list[dict]]:
    """Drop findings already reported for the same mtime."""
    fresh_oos = [p for p in result["out_of_scope"] if p not in reported or reported[p] != changed.get(p)]
    fresh_other = [
        h
        for h in result["claimed_by_other"]
        if h["path"] not in reported or reported[h["path"]] != changed.get(h["path"])
    ]
    return fresh_oos, fresh_other


def _format(out_of_scope: list[str], claimed_by_other: list[dict], own_patterns: list[str], enforce: bool) -> str:
    lines = ["[scope-claims] Changes outside this worktree's scope claims after a Bash command:"]
    for path in out_of_scope[:_MAX_LISTED]:
        lines.append(f"  out-of-scope: {path}")
    if len(out_of_scope) > _MAX_LISTED:
        lines.append(f"  ... and {len(out_of_scope) - _MAX_LISTED} more out-of-scope")
    for hit in claimed_by_other[:_MAX_LISTED]:
        lines.append(f"  claimed-by-other: {hit['path']} (holder {hit['holder']})")
    if len(claimed_by_other) > _MAX_LISTED:
        lines.append(f"  ... and {len(claimed_by_other) - _MAX_LISTED} more claimed-by-other")
    lines.append(f"Claimed scope: {' '.join(own_patterns)}")
    lines.append(
        "Inspect these files. Undo unintended edits yourself, or extend the claim with "
        "`python3 scripts/scope-claims.py claim <path>` when the change belongs to the task."
    )
    if enforce:
        lines.append("This claim was made with --enforce: resolve the out-of-scope changes before continuing.")
    return "\n".join(lines)


def main() -> None:
    if os.environ.get(_BYPASS_ENV) == "1":
        return
    started = time.monotonic()
    raw = read_stdin(timeout=2)
    if not raw:
        return
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return
    if data.get("tool_name") != "Bash":
        return

    cwd = data.get("cwd") or os.getcwd()
    if not _ledger_has_claim_files(cwd):
        return

    import scope_claims_lib as lib

    layout = lib.find_git_layout(cwd)
    if layout is None:
        return
    toplevel, common = layout
    ledger = lib.ledger_dir(common)
    if not ledger.is_dir():
        return
    own, other = lib.split_claims_for_worktree(lib.active_claims(ledger), toplevel)
    if not own:
        return

    changed_paths = lib.git_changed_files(toplevel, timeout_s=_GIT_TIMEOUT_S)
    if changed_paths is None:
        lib.append_event(ledger, {"event": "reconcile", "source": "hook", "reason": "git-status-failed"})
        return
    changed = lib.file_mtimes(toplevel, changed_paths)
    result = lib.reconcile(toplevel, own, other, changed)
    state_path = _reported_state_path(ledger, toplevel)
    reported = _load_reported(state_path)
    if result["enforce"]:
        # An enforced claim blocks on every call until the violation is resolved.
        out_of_scope, claimed_by_other = result["out_of_scope"], result["claimed_by_other"]
    else:
        out_of_scope, claimed_by_other = _new_findings(result, changed, reported)
    elapsed_ms = round((time.monotonic() - started) * 1000, 1)
    if out_of_scope or claimed_by_other:
        reason = "violation"
    elif result["out_of_scope"] or result["claimed_by_other"]:
        reason = "already-reported"
    else:
        reason = "clean"
    lib.append_event(
        ledger,
        {
            "event": "reconcile",
            "source": "hook",
            "reason": reason,
            "changed_count": len(changed),
            "out_of_scope_count": len(result["out_of_scope"]),
            "claimed_by_other_count": len(result["claimed_by_other"]),
            "new_findings": len(out_of_scope) + len(claimed_by_other),
            "enforce": result["enforce"],
            "elapsed_ms": elapsed_ms,
        },
    )
    if not out_of_scope and not claimed_by_other:
        return

    for path in out_of_scope:
        reported[path] = changed.get(path)
    for hit in claimed_by_other:
        reported[hit["path"]] = changed.get(hit["path"])
    try:
        lib._write_json_atomic(state_path, reported)
    except OSError:
        pass

    message = _format(out_of_scope, claimed_by_other, result["own_patterns"], result["enforce"])
    from hook_utils import record_governance

    command = ""
    tool_input = data.get("tool_input")
    if isinstance(tool_input, dict):
        command = str(tool_input.get("command") or "")
    record_governance(
        "scope_claims_violation",
        hook_name=HOOK_NAME,
        tool_name="Bash",
        hook_phase="post",
        severity="high" if result["enforce"] else "warning",
        blocked=bool(result["enforce"]),
        event=data,
        command=command,
        sub_rule="claimed-by-other" if claimed_by_other else "out-of-scope",
    )
    output: dict = {"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": message}}
    if result["enforce"]:
        output["decision"] = "block"
        output["reason"] = message
    print(json.dumps(output))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:  # fail open
        try:
            from hook_utils import hook_error

            hook_error(HOOK_NAME, exc)
        except Exception:
            pass
    sys.exit(0)
