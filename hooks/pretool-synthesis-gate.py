#!/usr/bin/env python3
# hook-version: 1.2.0
"""
PreToolUse:Write,Edit Hook: Consultation Synthesis Gate

Flags feature implementation when an ADR exists but consultation
synthesis is missing or BLOCKED. Forces agents to complete consultation
before writing implementation code.

Advice by default (lib/process_gate.py); VEXJOY_PROCESS_GATES=deny blocks the Write/Edit tool.

Detection logic:
- Tool is Write or Edit
- .adr-session.json exists (active ADR session)
- Target path is under agents/ or skills/ (any file type, tests included)
- No synthesis.md in the ADR consultation directory

Allow-through conditions:
- No .adr-session.json (no active ADR session)
- Target file is outside agents/ and skills/ (hooks/, scripts/, adr/, commands/, docs, root files)
- synthesis.md exists with explicit PROCEED verdict (forms: see _synthesis_verdict)
- SYNTHESIS_GATE_BYPASS=1 (session env, set by the consultation skill itself, or session grant; lib/bypass.py)

Block conditions:
- synthesis.md is missing (verdict is None)
- synthesis.md contains explicit BLOCKED verdict, a negated one (DO NOT PROCEED), or both verdicts
- synthesis.md exists but states no PROCEED or BLOCKED verdict (verdict is UNKNOWN --
  indicates incomplete consultation, truncated write, or merge conflict markers)

Stale sessions:
A session older than SESSION_STALE_AFTER_HOURS is almost always one that was
never closed rather than live consultation work. Staleness does NOT relax the
gate — a stale session blocks exactly as hard. It only adds the diagnosis (age,
registration date, ADR name, checklist state) and the close command to the
denial message, so the fix takes seconds instead of an investigation.
See scripts/adr-query.py close.

A crash exits 0 when the harness runs the hook directly. Under the Codex and
Antigravity adapters (VEXJOY_HOOK_RUNTIME) it exits 1, so --failure-policy
applies.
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
import re
import sys
import traceback
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "lib"))
import process_gate
from bypass import bypass_hint, bypass_source
from hook_utils import deny_tool_use, hook_error, record_governance
from stdin_timeout import read_stdin

_BYPASS_ENV = "SYNTHESIS_GATE_BYPASS"

# A session older than this is stale. Staleness NEVER changes whether this gate
# blocks — it only adds the diagnosis and the close command to the denial, so a
# stranded session is fixed in seconds instead of investigated for days.
# Kept in sync with SESSION_STALE_AFTER_HOURS in scripts/adr-query.py.
SESSION_STALE_AFTER_HOURS = 24

_CLOSE_COMMAND = "python3 scripts/adr-query.py close"

# Markdown checklist item: "- [ ] text" / "- [x] text".
_CHECKLIST_ITEM_RE = re.compile(r"^\s*-\s+\[([ xX])\]\s+\S", re.MULTILINE)

_VERDICT_LABEL_RE = re.compile(
    r"(?:(?:overall|final|combined|consensus|synthesis|consultation|adr)\s+)*"
    r"(?:verdict|adr consultation)(?:\s*\([^)]*\))?"
    r"(?:\s*(?:[:=]|\s[-\u2013\u2014]\s|\s(?=(?:do not|don't|not|cannot|can't|proceed|blocked)\b))\s*(?P<value>.*)|\s*$)",
    re.IGNORECASE,
)
_ONLY_VERDICT_RE = re.compile(
    r"\W*(?:(?:do not|don't|cannot|can't|not)\s+proceed|proceed|blocked)\W*$",
    re.IGNORECASE,
)
# "DO NOT PROCEED", "CANNOT SAFELY PROCEED", "NOT READY TO PROCEED", "PROCEED: NO".
_NEGATED_PROCEED_RE = re.compile(
    r"\b(?:NOT|CANNOT|NEVER|UNABLE|\w+N'T)(?:\s+(?!BLOCK)\w+){0,3}\s+PROCEED\b"
    r"|\bNO\s+PROCEED\b"
    r"|\bPROCEED\s+(?:IS|REMAINS)\s+(?:NOT|BLOCKED)\b"
    r"|\bPROCEED\s*[:=?]\s*(?:NOT?|BLOCKED)\b(?!\s*-?\w)"
)
# The unfilled template line: [PROCEED | BLOCKED].
_TEMPLATE_RE = re.compile(r"PROCEED\s*(?:\||/|\bOR\b)\s*BLOCK|BLOCK(?:ED)?\s*(?:\||/|\bOR\b)\s*PROCEED")

# Directories that ARE implementation — every file under them is gated.
# Everything else (docs, config, CI, plans, scripts, hooks) passes through.
_GATED_PREFIXES = (
    "/agents/",
    "/skills/",
)


def _is_gated(file_path: str) -> bool:
    """Return True if this file is implementation that requires consultation.

    The rule is the directory alone: any file under agents/ or skills/ (agent
    and skill markdown, references, assets, scripts, their tests). Skills and
    agents are implemented mostly in markdown, so a file-type filter would let
    most of their implementation through. Files elsewhere are not gated.
    """
    normalised = file_path.replace("\\", "/")
    return any(prefix in normalised for prefix in _GATED_PREFIXES)


def _load_session(base_dir: Path) -> dict | None:
    """Load .adr-session.json from base_dir. Returns None if absent or malformed.

    Non-object JSON (a list, string, or number) is malformed too: returning it
    raised AttributeError downstream, which fail-open caught but logged as a
    hook error on every single Write.
    """
    session_path = base_dir / ".adr-session.json"
    if not session_path.is_file():
        return None
    try:
        session = json.loads(session_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None
    return session if isinstance(session, dict) else None


def _format_age(age: timedelta) -> str:
    """Render a session age as a short human string, e.g. '3d 4h' or '20m'."""
    total_minutes = max(int(age.total_seconds()) // 60, 0)
    days, remainder = divmod(total_minutes, 60 * 24)
    hours, minutes = divmod(remainder, 60)
    if days:
        return f"{days}d {hours}h"
    if hours:
        return f"{hours}h {minutes}m"
    return f"{minutes}m"


def _checklist_state(base_dir: Path, session: dict) -> str:
    """Describe the registered ADR's checklist. Returns 'unknown (...)' if unreadable."""
    adr_path = session.get("adr_path")
    if not isinstance(adr_path, str):
        return "unknown (session records no ADR path)"
    normalised = adr_path.replace("\\", "/")
    parts = normalised.split("/")
    if (
        normalised.startswith("/")
        or ".." in parts
        or not normalised.startswith("adr/")
        or not normalised.endswith(".md")
    ):
        return "unknown (session ADR path is not a repo-relative adr/*.md file)"
    adr_file = base_dir / normalised
    if not adr_file.is_file():
        return "unknown (ADR file is missing)"
    try:
        content = adr_file.read_text(encoding="utf-8")
    except OSError:
        return "unknown (ADR file is unreadable)"
    marks = [m.group(1).lower() for m in _CHECKLIST_ITEM_RE.finditer(content)]
    if not marks:
        return "the ADR has no checklist"
    unchecked = sum(1 for mark in marks if mark != "x")
    if unchecked == 0:
        return f"COMPLETE ({len(marks)} of {len(marks)} items checked)"
    return f"incomplete ({unchecked} of {len(marks)} items unchecked)"


def _stale_session_note(base_dir: Path, session: dict, adr_name: str) -> str:
    """Return an actionable stale-session note, or '' when the session is fresh.

    Never raises: any unexpected shape yields '' so the denial falls back to the
    normal consultation guidance rather than failing the hook.
    """
    try:
        raw = session.get("registered_at")
        if not isinstance(raw, str):
            return ""
        registered = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if registered.tzinfo is None:
            registered = registered.replace(tzinfo=timezone.utc)
        age = datetime.now(timezone.utc) - registered
        if age < timedelta(hours=SESSION_STALE_AFTER_HOURS):
            return ""
        checklist = _checklist_state(base_dir, session)
    except (AttributeError, OSError, TypeError, ValueError):
        return ""

    return (
        f"\n\nSTALE ADR SESSION — this, not your write, is probably the real problem.\n"
        f"  age:           {_format_age(age)} old (registered {raw})\n"
        f"  adr:           {adr_name}\n"
        f"  checklist:     {checklist}\n"
        f"A session older than {SESSION_STALE_AFTER_HOURS}h is usually one that was never closed. "
        f"It keeps blocking every Write/Edit under agents/ and skills/ until it is closed.\n"
        f"If that ADR's work is done, end the session:  {_CLOSE_COMMAND}\n"
        f"If consultation is genuinely still open, use the assessment skill (ADR consultation) on {adr_name} instead."
    )


def _clean_line(line: str) -> str:
    """Strip markdown decoration (heading, list, quote, emphasis, struck text) from one line."""
    line = re.sub(r"~~.*?~~", "", line).replace("\u2019", "'")
    line = re.sub(r"[*`]|__", "", line)
    return re.sub(r"^\s*(?:[#>+\-\s]|\d+[.)]\s)*", "", line).strip()


def _classify_verdict(text: str) -> str | None:
    """Read one verdict phrase as PROCEED or BLOCKED; None when it decides neither."""
    text = text.upper().strip(" \t[](){}\"':.")
    if _TEMPLATE_RE.match(text):
        return None
    if _NEGATED_PROCEED_RE.search(text):
        return "BLOCKED"
    text = re.sub(r"\b(?:NOT|NON|NO|NONE|NOTHING|ZERO|0)[\s-]+BLOCK(?:ED|ING|ERS?)?\b", "", text)
    if text.startswith("PROCEED"):
        return "PROCEED"
    if re.search(r"\bBLOCK(?:ED)?\b", text):
        return "BLOCKED"
    return "PROCEED" if re.search(r"\bPROCEED\b", text) else None


def _synthesis_verdict(synthesis_path: Path) -> str | None:
    """
    Return the verdict string from synthesis.md, or None if the file is missing.

    Reads explicit verdicts first: `Verdict: X` (heading, list item, or bold), a
    `Verdict` heading followed by X, and a line holding only X. With none of
    those, a line that opens with PROCEED or says not to proceed decides.
    Table rows are per-agent verdicts and never decide. Negated forms count as
    BLOCKED, and BLOCKED wins when two verdicts disagree.
    Returns 'PROCEED', 'BLOCKED', or 'UNKNOWN' if no verdict is found.
    """
    if not synthesis_path.is_file():
        return None
    try:
        # A decoding error must not reach the crash handler, which allows the write.
        raw_lines = synthesis_path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return None

    explicit: list[str | None] = []
    prose: list[str | None] = []
    after_heading = False  # the previous text line was a bare `Verdict` label
    for raw in raw_lines:
        line = _clean_line(raw)
        if not re.search(r"\w", line):
            continue
        is_heading = raw.lstrip().startswith("#")
        expects_value, after_heading = after_heading, False
        if line.startswith("|"):
            continue
        label = _VERDICT_LABEL_RE.match(line)
        if label:
            value = (label.group("value") or "").strip()
            if value:
                explicit.append(_classify_verdict(value))
            else:
                after_heading = True
        elif not is_heading and (expects_value or _ONLY_VERDICT_RE.match(line)):
            explicit.append(_classify_verdict(line))
        elif re.match(r"(?:PROCEED|BLOCKED)\b", line) or _NEGATED_PROCEED_RE.search(line.upper()):
            prose.append(_classify_verdict(line))

    for verdicts in (explicit, prose):
        if "BLOCKED" in verdicts:
            return "BLOCKED"
        if "PROCEED" in verdicts:
            return "PROCEED"
    return "UNKNOWN"


def _deny(reason: str, event: dict) -> None:
    if not process_gate.blocks():
        process_gate.advise("synthesis-gate", reason, event)
    deny_tool_use("PreToolUse", reason + "\n" + bypass_hint(_BYPASS_ENV, bash=False))


def main() -> None:
    debug = os.environ.get("CLAUDE_HOOKS_DEBUG")

    raw = read_stdin(timeout=2)
    try:
        event = json.loads(raw)
    except (json.JSONDecodeError, ValueError):
        sys.exit(0)

    # tool_name filter removed — matcher "Write|Edit" in settings.json prevents
    # this hook from spawning for non-matching tools.

    # Bypass: session env (set by the consultation skill itself) or a session grant.
    via = bypass_source(_BYPASS_ENV, session_id=event.get("session_id") if isinstance(event, dict) else None)
    if via:
        if debug:
            print(f"[synthesis-gate] Bypassed via SYNTHESIS_GATE_BYPASS=1 ({via})", file=sys.stderr)
        if via != "env":
            record_governance(
                "hook_bypass",
                hook_name="pretool-synthesis-gate",
                tool_name=str(event.get("tool_name") or "Write"),
                hook_phase="pre",
                severity="medium",
                blocked=False,
                event=event,
                sub_rule=via,
            )
        sys.exit(0)

    tool_input = event.get("tool_input", {})
    file_path = tool_input.get("file_path", "")
    if not file_path:
        sys.exit(0)

    # Only gate implementation code: any file under agents/ or skills/.
    # Everything outside them (docs, config, CI, plans, scripts) passes through.
    if not _is_gated(file_path):
        if debug:
            print(f"[synthesis-gate] Not implementation code, allowing: {file_path}", file=sys.stderr)
        sys.exit(0)

    # Resolve project root: prefer event["cwd"], then CLAUDE_PROJECT_DIR, then cwd.
    cwd_str = event.get("cwd") or os.environ.get("CLAUDE_PROJECT_DIR", ".")
    base_dir = Path(cwd_str).resolve()

    session = _load_session(base_dir)
    if session is None:
        # No active ADR session — gate is dormant.
        if debug:
            print("[synthesis-gate] No .adr-session.json found — allowing through", file=sys.stderr)
        sys.exit(0)

    domain = session.get("domain", "")
    adr_name = domain or Path(session.get("adr_path", "unknown")).stem

    if debug:
        print(f"[synthesis-gate] Active ADR session: domain={adr_name}", file=sys.stderr)

    # Diagnosis only. This never affects whether the gate blocks below — it is
    # appended to a denial that has already been decided.
    stale_note = _stale_session_note(base_dir, session, adr_name)

    # Locate synthesis.md: adr/{domain}/synthesis.md
    synthesis_path = base_dir / "adr" / adr_name / "synthesis.md"
    verdict = _synthesis_verdict(synthesis_path)
    label = "BLOCKED" if process_gate.blocks() else "ADVICE"

    if verdict is None:
        # synthesis.md is missing — block until consultation is run.
        record_governance(
            "policy_violation",
            hook_name="pretool-synthesis-gate",
            tool_name=str(event.get("tool_name") or "Write"),
            hook_phase="pre",
            severity="medium",
            blocked=process_gate.blocks(),
            event=event,
            sub_rule="missing-synthesis",
        )
        print(
            f"[synthesis-gate] {label}: Consultation required. "
            f"Consult on {adr_name} first.\n"
            f"[fix-with-skill] assessment\n"
            f"[synthesis-gate] Expected: {synthesis_path}{stale_note}",
            file=sys.stderr,
        )
        _deny(
            f"ADR consultation required before implementing {adr_name}. "
            f"[fix-with-skill] assessment\n"
            f"Call the Skill tool with `assessment`. The consultation must generate "
            f"{synthesis_path}.{stale_note}",
            event,
        )
        sys.exit(0)

    if verdict == "BLOCKED":
        record_governance(
            "policy_violation",
            hook_name="pretool-synthesis-gate",
            tool_name=str(event.get("tool_name") or "Write"),
            hook_phase="pre",
            severity="high",
            blocked=process_gate.blocks(),
            event=event,
            sub_rule="verdict-blocked",
        )
        print(
            f"[synthesis-gate] {label}: Consultation verdict is BLOCKED for {adr_name}.\n"
            f"[synthesis-gate] Review {synthesis_path} and resolve concerns before implementing.{stale_note}",
            file=sys.stderr,
        )
        _deny(
            f"ADR consultation verdict is BLOCKED for {adr_name}. "
            f"Review {synthesis_path} and resolve all concerns before implementing.{stale_note}",
            event,
        )
        sys.exit(0)

    if verdict == "UNKNOWN":
        record_governance(
            "policy_violation",
            hook_name="pretool-synthesis-gate",
            tool_name=str(event.get("tool_name") or "Write"),
            hook_phase="pre",
            severity="medium",
            blocked=process_gate.blocks(),
            event=event,
            sub_rule="verdict-unknown",
        )
        print(
            f"[synthesis-gate] {label}: synthesis.md exists but states no PROCEED or BLOCKED verdict for {adr_name}.\n"
            f"[synthesis-gate] The consultation may be incomplete, truncated, or contain merge conflict markers.\n"
            f"[synthesis-gate] Review {synthesis_path} and ensure it contains an explicit PROCEED or BLOCKED verdict."
            f"{stale_note}",
            file=sys.stderr,
        )
        _deny(
            f"ADR synthesis.md for {adr_name} has no clear PROCEED or BLOCKED verdict. "
            f"The consultation may be incomplete or truncated. "
            f"Review {synthesis_path} and state the verdict on its own line: "
            f"`## Verdict: PROCEED` or `## Verdict: BLOCKED`.{stale_note}",
            event,
        )
        sys.exit(0)

    # Explicit PROCEED — allow through.
    if debug:
        print(f"[synthesis-gate] Verdict=PROCEED for {adr_name} — allowing through", file=sys.stderr)
    sys.exit(0)


if __name__ == "__main__":
    exit_code = 0
    try:
        main()
    except SystemExit:
        pass  # a deny is JSON on stdout; the exit code stays 0
    except Exception as e:
        hook_error("pretool-synthesis-gate", e)
        # Run directly, a crashed hook must not block tools. The adapters read exit 1
        # as a failed hook and apply --failure-policy; exit 0 reads as an allow.
        exit_code = 1 if os.environ.get("VEXJOY_HOOK_RUNTIME") in ("codex", "antigravity") else 0
    sys.exit(exit_code)
