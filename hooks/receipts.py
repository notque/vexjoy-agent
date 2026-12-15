#!/usr/bin/env python3
# hook-version: 1.0.0
"""
Receipts hook: verification evidence behind "tests pass" (ADR: adr/receipts.md)

One file, three registrations. Advisory only: it never blocks.

- PostToolUse / PostToolUseFailure (Bash): when the command runs a test, lint,
  typecheck, or build, record a receipt: the statable outcome per kind and a git
  fingerprint of the working tree. Other commands exit at a regex check.
- PreToolUse (Bash): before `git commit`, `gh pr create|edit|comment|review`, or
  `gh issue create|edit|comment`, add context when (a) code files changed after
  the last passing run of a kind this session ran, (b) the last run of a kind
  failed, (c) the outgoing text claims a check passed that receipts contradict
  or later edits made stale, or (d) the text holds home paths or the username.
- Stop: when the final message claims a check passed and receipts show it
  failed last or files changed since, re-wake once with the evidence.

Silent when the session has no receipts and the text has no leaks. A claim with
no receipt stays silent: runs also happen in other terminals and in CI.

Kill switch: VEXJOY_RECEIPTS_DISABLE=1.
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
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "lib"))
from stdin_timeout import read_stdin

# Heavy modules load only after the cheap gate in main() passes (hook budget: most
# Bash calls are neither checks nor publishing commands).
rl = None


def _load() -> None:
    global rl, async_rewake, context_output, get_tool_input, get_tool_output, get_tool_result
    global hook_error, is_tool_error, redact_text
    import receipts_lib
    from hook_utils import (
        async_rewake,
        context_output,
        get_tool_input,
        get_tool_output,
        get_tool_result,
        hook_error,
        is_tool_error,
    )
    from secret_redact import redact_text

    rl = receipts_lib


_DISABLE_ENV = "VEXJOY_RECEIPTS_DISABLE"
_CHECK_HINT = re.compile(
    r"pytest|py\.test|go\s+(?:test|vet|build)|cargo\s|jest|vitest|\btest\b|ruff\s|eslint|prettier|golangci|"
    r"shellcheck|mypy|pyright|\btsc\b|\bbuild\b|unittest|make\s"
)
_OUTGOING_HINT = re.compile(r"\bgit\b[^|;&]*\bcommit\b|\bgh\b[^|;&]*\b(?:pr|issue)\b")
_MAX_LIST = 6


def _session(event: dict) -> str:
    sid = event.get("session_id")
    return sid if isinstance(sid, str) else ""


def _cwd(event: dict) -> str:
    return event.get("cwd") or os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()


def _nonzero_exit(result: object) -> bool:
    """Codex and the Antigravity adapter report ``exit_code``; Claude and Factory report ``is_error``/``exitCode``."""
    if not isinstance(result, dict):
        return False
    code = result.get("exit_code")
    try:
        return code is not None and int(code) != 0
    except (TypeError, ValueError):
        return False


def _clip_cmd(cmd: str) -> str:
    flat = " ".join(redact_text(cmd).split())
    return flat if len(flat) <= 120 else flat[:119] + "…"


# ---------- record ----------


def handle_post(event: dict, failed_event: bool) -> None:
    tool_input = get_tool_input(event)
    command = tool_input.get("command", "")
    if not command or not _CHECK_HINT.search(command) or not rl.is_check_command(command):
        return
    result = get_tool_result(event)
    output = get_tool_output(result)
    if failed_event:
        output = "\n".join(filter(None, [output, str(event.get("error") or "")]))
    if isinstance(result, dict) and result.get("stderr"):
        output = f"{output}\n{result['stderr']}"
    background = bool(tool_input.get("run_in_background")) or (
        isinstance(result, dict) and bool(result.get("backgroundTaskId") or result.get("interrupted"))
    )
    succeeded = not (failed_event or is_tool_error(result) or _nonzero_exit(result))
    parsed = rl.parse_outcomes(command, output, succeeded, background)
    cwd = _cwd(event)
    if not parsed["kinds"]:
        rl.log_event("not_statable", families=parsed["families"], reasons=parsed["not_statable"])
        return
    fp = rl.fingerprint(cwd)
    if fp is None:
        rl.log_event("no_repo", families=parsed["families"])
        return
    receipt = {
        "ts": round(time.time(), 3),
        "cmd": _clip_cmd(command),
        "kinds": parsed["kinds"],
        "not_statable": parsed["not_statable"],
        "fp": fp,
    }
    ok = rl.save_receipt(_session(event), receipt)
    rl.log_event(
        "recorded" if ok else "save_failed", kinds=parsed["kinds"], dirty=len(fp["dirty"]), capped=fp["capped"]
    )
    if ok and int(time.time()) % 50 == 0:
        rl.prune()


# ---------- advise before publishing ----------


def _fmt_files(files: list[str]) -> str:
    shown = ", ".join(files[:_MAX_LIST])
    return shown + (f" (+{len(files) - _MAX_LIST} more)" if len(files) > _MAX_LIST else "")


def evidence_lines(receipts: list[dict], root: str, scope: set[str] | None = None) -> list[str]:
    lines = []
    for kind, row in sorted(rl.unverified(receipts, root).items()):
        if row.get("no_pass") or row["last_outcome"] == "failed":
            lines.append(f"- {kind}: the last run failed (`{row['last_cmd']}`), with no passing run after it")
            continue
        changed = [p for p in row["changed"] if scope is None or p in scope]
        if changed:
            lines.append(f"- {kind}: changed after the last passing run (`{row['last_cmd']}`): {_fmt_files(changed)}")
    return lines


def claim_lines(findings: list[dict]) -> list[str]:
    lines = []
    for f in findings:
        if f["state"] == "contradicted":
            lines.append(f'- claim "{f["quote"]}": the last {f["kind"]} run failed (`{f["cmd"]}`)')
        elif f["state"] == "stale":
            lines.append(
                f'- claim "{f["quote"]}": files changed after the last passing {f["kind"]} run: '
                f"{_fmt_files(f['changed'])}"
            )
    return lines


def _commit_scope(command: str, root: str) -> set[str] | None:
    staged = rl._git(root, "diff", "--cached", "--name-only", "-z")
    if staged is None:
        return None
    scope = {p for p in staged.split("\0") if p}
    if re.search(r"\bcommit\b[^|;&]*\s(?:-a\b|--all\b|-\w*a\w*\b)", command):
        tracked = rl._git(root, "diff", "--name-only", "-z")
        scope |= {p for p in (tracked or "").split("\0") if p}
    return scope


def handle_pre(event: dict) -> None:
    command = get_tool_input(event).get("command", "")
    if not command or not _OUTGOING_HINT.search(command):
        return
    cwd = _cwd(event)
    out = rl.outgoing_text(command, cwd)
    if out is None:
        return
    action, text = out
    root = rl.repo_root(cwd)
    receipts = rl.load_receipts(_session(event), root) if root else []
    lines: list[str] = []
    if receipts and root and action in ("commit", "pr create", "pr edit"):
        scope = _commit_scope(command, root) if action == "commit" else None
        lines += evidence_lines(receipts, root, scope)
    if receipts and root and text:
        lines += claim_lines(rl.check_claims(text, receipts, root))
    leaks = rl.path_leaks(text)
    if leaks:
        lines.append(f"- the {action} text names local paths or the username: {', '.join(leaks)}")
    if not lines:
        rl.log_event("pre_silent", action=action, receipts=len(receipts))
        return
    rl.log_event("pre_advisory", action=action, items=len(lines), leaks=len(leaks))
    msg = (
        f"[receipts] Before this {action}, the session's own run records show:\n"
        + "\n".join(lines)
        + "\nAdvisory. Rerun the check, or say in the text which state is unverified; write paths repo-relative "
        "or with `~`. Then continue."
    )
    context_output("PreToolUse", msg).print_and_exit(0)


# ---------- stop ----------


def _seen(session_id: str, digest: str) -> bool:
    if not session_id or "/" in session_id:
        return True
    dedup_dir = rl.STATE_DIR / "stop-dedup"
    marker = dedup_dir / f"{session_id}-{digest}"
    if marker.exists():
        return True
    try:
        dedup_dir.mkdir(parents=True, exist_ok=True)
        marker.touch()
    except OSError:
        return True
    return False


def handle_stop(event: dict) -> None:
    if event.get("stop_hook_active"):
        return
    session_id = _session(event)
    root = rl.repo_root(_cwd(event))
    if not root:
        return
    receipts = rl.load_receipts(session_id, root)
    if not receipts:
        return
    text = event.get("last_assistant_message")
    rows: list[dict] = []
    if not isinstance(text, str) or not text:
        tp = event.get("transcript_path")
        rows = rl.read_tail(tp) if isinstance(tp, str) and tp else []
        text = rl.last_assistant_text(rows)
    unknown = rl.unknown_record_types(rows)
    if unknown:
        rl.log_event("transcript_unknown_types", types=unknown)
    findings = rl.check_claims(text, receipts, root)
    states = [f["state"] for f in findings]
    rl.log_event("stop_claims", claims=len(findings), states=states)
    lines = claim_lines(findings)
    if not lines or _seen(session_id, rl.text_hash(text)):
        return
    msg = (
        "[receipts] Your last message claims a check passed, but this session's run records disagree:\n"
        + "\n".join(lines)
        + "\nRerun the check and report the real result, or correct the claim. Advisory; then continue with the "
        "user's request.\n"
    )
    async_rewake(msg, "A verification claim doesn't match the run records")


def main() -> None:
    if os.environ.get(_DISABLE_ENV) == "1":
        sys.exit(0)
    raw = read_stdin(timeout=2)
    try:
        event = json.loads(raw)
    except (json.JSONDecodeError, ValueError):
        sys.exit(0)
    if not isinstance(event, dict):
        sys.exit(0)
    name = event.get("hook_event_name")
    if name in ("PostToolUse", "PostToolUseFailure", "PreToolUse"):
        tool_input = event.get("tool_input")
        command = tool_input.get("command", "") if isinstance(tool_input, dict) else str(tool_input or "")
        gate = _OUTGOING_HINT if name == "PreToolUse" else _CHECK_HINT
        if not isinstance(command, str) or not gate.search(command):
            sys.exit(0)  # the common case: exit before loading anything heavy
    elif name != "Stop":
        sys.exit(0)
    try:
        _load()
        if name in ("PostToolUse", "PostToolUseFailure") and event.get("tool_name", "Bash") == "Bash":
            handle_post(event, failed_event=name == "PostToolUseFailure")
        elif name == "PreToolUse" and event.get("tool_name", "Bash") == "Bash":
            handle_pre(event)
        elif name == "Stop":
            handle_stop(event)
    except SystemExit:
        raise
    except Exception as e:
        if rl is not None:
            hook_error("receipts", e)  # loaded with the heavy modules
        else:
            print(f"[receipts] load failed: {type(e).__name__}", file=sys.stderr)
    sys.exit(0)


if __name__ == "__main__":
    main()
