#!/usr/bin/env python3
# hook-version: 1.1.1
"""
Local Security Review Hook (ADR: adr/local-security-review.md)

Single-file hook that dispatches on the `hook_event_name` field of the JSON it
reads from stdin. Two paths, no Agent SDK, no API key, no network calls:

| Event       | Condition                       | Behavior                                            |
|-------------|---------------------------------|-----------------------------------------------------|
| PreToolUse  | Bash command contains git commit| Scan STAGED files via scripts/security-review-scan. |
|             |                                 | HIGH/CRITICAL -> JSON permissionDecision:deny.      |
| PostToolUse | Edit / Write / MultiEdit        | Scan the just-edited file via the same scanner rules|
|             |                                 | and inject findings as ADVISORY additionalContext.  |
|             |                                 | Never blocks (PostToolUse runs after the edit) —    |
|             |                                 | matches Anthropic's edit-time firing.               |

The commit gate (PreToolUse) is this hook's only blocking path. PostToolUse is
advisory — it informs but never denies, mirroring Anthropic's edit-time
PostToolUse reminders.

The commit gate is a best-effort layer, not a guarantee: it catches the shapes
its rules know, and a clean scan means no rule matched. Every staged file gets
the anchored secret signatures whatever its extension (the scanner's docstring
says what each file type gets). Out of reach by design: a PreToolUse hook runs
before the Bash command, so files that the same command stages (`git add x &&
git commit` in one call) are not in the index yet and are not scanned. The
same holds for changes `git commit -a`, `git commit --include` or `git commit
<paths>` stage while committing: the gate sees the index as it was before. The
gitignore rules and the unified gate's staged-secret checks are the backstops
for that case.

The deterministic regex layer is `scripts/security-review-scan.py` (the single
source of detection rules — called as a subprocess with `--staged --format json`
on PreToolUse, or loaded lazily on PostToolUse for supported extensions).

Contracts:
- PreToolUse deny mirrors `hooks/pretool-branch-safety.py` /
  `hooks/pretool-config-protection.py`: stdout JSON
  `{"hookSpecificOutput": {"hookEventName": "PreToolUse",
  "permissionDecision": "deny", "permissionDecisionReason": ...}}`, exit 0.

Bypass / kill switches:
- VEXJOY_SECURITY_REVIEW_SKIP=1     disables the commit BLOCK (deliberate override). Set it in
                                    the session env, or as a prefix on the commit command
                                    itself (no restart): `VEXJOY_SECURITY_REVIEW_SKIP=1 git commit`.
                                    Either way the hook records a security_bypass governance event.
- VEXJOY_SECURITY_REVIEW_DISABLE=1  disables the hook entirely (both events).
- Both also accept a session grant, no restart:
  `python3 scripts/hook-bypass.py grant VEXJOY_SECURITY_REVIEW_SKIP` (lib/bypass.py).

Fail-open: any internal error allows the commit and prints a warning to stderr.
A crashed hook never blocks a tool and never stalls a session. A scanner that
crashes, times out or reports an incomplete scan (exit 2) still lets a commit
through when nothing blocking was found, but not silently: the hook adds a
warning naming what was not scanned to the model's context.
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

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "lib"))
from bypass import bypass_hint, bypass_source, gated_by_regex, inline_bypass_check
from git_cmd import GIT_COMMIT_RE, extract_commit_cwds, normalize_bash_path
from hook_utils import (
    context_output,
    deny_tool_use,
    empty_output,
    hook_error,
    record_governance,
)
from stdin_timeout import read_stdin

_SKIP_ENV = "VEXJOY_SECURITY_REVIEW_SKIP"
_DISABLE_ENV = "VEXJOY_SECURITY_REVIEW_DISABLE"

# Matches a `git commit` invocation anywhere in the Bash command string.
_GIT_COMMIT_RE = GIT_COMMIT_RE

# Lightweight extension mirror of scripts/security-review-scan.py's
# SUPPORTED_EXTENSIONS so PostToolUse skips unsupported files before importing
# the scanner module.
_SUPPORTED_EXTENSIONS = frozenset(
    {
        ".py",
        ".go",
        ".js",
        ".ts",
        ".rb",
        ".java",
        ".php",
        ".kt",
        ".swift",
        ".jsx",
        ".tsx",
        ".mjs",
        ".cjs",
        ".mts",
        ".cts",
        ".vue",
        ".svelte",
        ".pyi",
        ".ipynb",
        ".html",
        ".htm",
        ".yml",
        ".yaml",
        ".md",
        ".mdx",
        ".txt",
        ".rst",
        ".json",
    }
)

# The scanner stops itself after this many seconds and reports what it did not
# scan, so its partial result arrives before the subprocess timeout kills it.
_SCAN_TIME_BUDGET_SECONDS = 20
_SCAN_TIMEOUT_SECONDS = 30
# At most this many incomplete-scan reasons are shown, each cut to this length.
_INCOMPLETE_SHOWN = 5
_INCOMPLETE_CHARS = 300


# Resolve the scanner relative to this file so the hook works from any cwd
# (deployed copies live under ~/.claude/hooks/ alongside scripts/).
def _scanner_path() -> Path | None:
    """Locate scripts/security-review-scan.py from known deploy layouts."""
    here = Path(__file__).resolve()
    candidates = [
        here.parent.parent / "scripts" / "security-review-scan.py",  # repo: hooks/ -> scripts/
        here.parent / "scripts" / "security-review-scan.py",
        Path(os.path.expanduser("~/.claude/scripts/security-review-scan.py")),
    ]
    for c in candidates:
        if c.is_file():
            return c
    return None


def _extract_effective_cwd(command: str, default_cwd: str | None) -> str | None:
    """Return the first `git commit` target cwd (backwards-compat wrapper)."""
    cwds = extract_commit_cwds(command, default_cwd)
    if cwds:
        return cwds[0]
    return normalize_bash_path(default_cwd) if default_cwd else default_cwd


def _run_scanner(cwd: str | None, staged: bool = True) -> dict | None:
    """Run the deterministic scanner over staged files; return parsed JSON.

    Returns None on any failure (scanner missing, subprocess error, malformed
    output) so callers fail open. The scanner exits 1 on HIGH/CRITICAL and 2
    on an incomplete scan; both still print the JSON report, which is what is
    read, not the exit code. The scanner resolves staged paths from the
    repository top level itself, so any directory inside the repo works as cwd.
    """
    scanner = _scanner_path()
    if scanner is None:
        return None
    args = [sys.executable, str(scanner), "--format", "json"]
    if staged:
        args += ["--staged", "--time-budget", str(_SCAN_TIME_BUDGET_SECONDS)]
    try:
        result = subprocess.run(
            args,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=_SCAN_TIMEOUT_SECONDS,
            cwd=cwd or None,
        )
    except (subprocess.TimeoutExpired, OSError):
        return None
    try:
        return json.loads(result.stdout)
    except (json.JSONDecodeError, ValueError):
        return None


def _format_findings(findings: list[dict], cap: int = 20) -> str:
    """Render HIGH/CRITICAL findings as a compact, file:line list."""
    lines = []
    for f in findings[:cap]:
        lines.append(
            f"  [{f.get('severity', '?')}] {f.get('file', '?')}:{f.get('line', '?')}"
            f" — {f.get('rule', '?')}: {f.get('match', '')}"
        )
    if len(findings) > cap:
        lines.append(f"  ... and {len(findings) - cap} more")
    return "\n".join(lines)


def _incomplete_reasons(report: dict) -> list[str]:
    """The scanner's reasons the scan did not finish (empty when it did)."""
    reasons = (report.get("summary") or {}).get("incomplete") or []
    if not isinstance(reasons, list):
        return ["the scanner reported an incomplete scan"]
    return [str(r)[:_INCOMPLETE_CHARS] for r in reasons]


def _format_incomplete(reasons: list[str]) -> str:
    lines = [f"  - {r}" for r in reasons[:_INCOMPLETE_SHOWN]]
    if len(reasons) > _INCOMPLETE_SHOWN:
        lines.append(f"  ... and {len(reasons) - _INCOMPLETE_SHOWN} more")
    return "\n".join(lines)


def _warn_unscanned(message: str) -> None:
    """Allow the commit, with the warning in the model's context as well as on stderr."""
    text = f"[security-review] WARNING: {message}"
    print(text, file=sys.stderr)
    context_output("PreToolUse", text).print_and_exit()


def _exit_if_disabled_by_grant(event: dict) -> None:
    """Session grant for the full kill switch (the env form exits at the top of main).

    Checked only after a handler's own early exit, so a gated no-op stays free of side effects.
    """
    via = bypass_source(_DISABLE_ENV, session_id=event.get("session_id"))
    if not via:
        return
    if os.environ.get("CLAUDE_HOOKS_DEBUG"):
        print(f"[security-review] Disabled via {_DISABLE_ENV}=1 ({via})", file=sys.stderr)
    record_governance(
        "hook_bypass",
        hook_name="security-review-hook",
        tool_name=str(event.get("tool_name") or ""),
        hook_phase="pre" if event.get("hook_event_name") == "PreToolUse" else "post",
        severity="medium",
        blocked=False,
        event=event,
        sub_rule=via,
    )
    sys.exit(0)


def handle_pre_tool_use(event: dict) -> None:
    """PreToolUse: block `git commit` when staged files have HIGH/CRITICAL findings."""
    command = (event.get("tool_input") or {}).get("command", "")
    if not isinstance(command, str) or not _GIT_COMMIT_RE.search(command):
        sys.exit(0)
    _exit_if_disabled_by_grant(event)

    # Deliberate per-commit override — let the commit through. The session env
    # works, and so does a prefix on the commit itself, so an agent the user
    # told to skip needs no restart.
    gated = gated_by_regex(_GIT_COMMIT_RE)
    skip_via = bypass_source(_SKIP_ENV, command, gated, session_id=event.get("session_id"))
    if skip_via:
        if os.environ.get("CLAUDE_HOOKS_DEBUG"):
            print(f"[security-review] Bypassed via {_SKIP_ENV}=1 ({skip_via})", file=sys.stderr)
        record_governance(
            "security_bypass",
            hook_name="security-review-hook",
            tool_name="Bash",
            hook_phase="pre",
            severity="medium",
            blocked=False,
            event=event,
            command=command,
        )
        sys.exit(0)

    default_cwd = event.get("cwd") or os.environ.get("CLAUDE_PROJECT_DIR")
    cwds = extract_commit_cwds(command, default_cwd)
    if not cwds:
        cwds = [normalize_bash_path(default_cwd) if default_cwd else default_cwd]

    seen_cwds: set[str | None] = set()
    blocking: list[dict] = []
    incomplete: list[str] = []
    critical_total = 0
    high_total = 0
    unavailable = False

    for cwd in cwds:
        if cwd in seen_cwds:
            continue
        seen_cwds.add(cwd)

        report = _run_scanner(cwd, staged=True)
        if not isinstance(report, dict):
            unavailable = True
            continue

        findings = report.get("findings", [])
        blocking.extend(f for f in findings if f.get("severity") in ("HIGH", "CRITICAL"))
        incomplete.extend(_incomplete_reasons(report))
        summary = report.get("summary", {})
        critical_total += int(summary.get("critical", 0) or 0)
        high_total += int(summary.get("high", 0) or 0)

    if not blocking:
        if unavailable:
            # Fail open — the scanner is unavailable, crashed or timed out.
            _warn_unscanned(
                "scanner unavailable, crashed or timed out, so the staged files were NOT scanned — "
                "allowing commit (fail-open). Run `python3 scripts/security-review-scan.py --staged` to see why."
            )
        if incomplete:
            _warn_unscanned(
                "the security scan of the staged files did not finish and found nothing blocking in what "
                "it read — allowing commit (fail-open). Not scanned:\n" + _format_incomplete(incomplete)
            )
        sys.exit(0)

    reason = (
        f"Security review BLOCKED this commit: "
        f"{critical_total} critical, {high_total} high finding(s) "
        f"in staged files.\n"
        f"{_format_findings(blocking)}\n"
        f"Fix the findings. If a flagged line is deliberate test data (for example a fixture that "
        f"exercises this scanner), end that line with `# security-review: ignore` and a short reason.\n"
        + bypass_hint(_SKIP_ENV, bash=True)
    )
    why_not = inline_bypass_check(command, _SKIP_ENV, gated)[1]
    if why_not:
        reason += "\n" + why_not
    if incomplete:
        reason += "\nThe scan also did not finish; not scanned:\n" + _format_incomplete(incomplete)
    record_governance(
        "security_block",
        hook_name="security-review-hook",
        tool_name="Bash",
        hook_phase="pre",
        severity="high",
        blocked=True,
        event=event,
        command=command,
    )
    print("[security-review] BLOCKED commit — HIGH/CRITICAL staged findings:", file=sys.stderr)
    print(_format_findings(blocking), file=sys.stderr)
    deny_tool_use("PreToolUse", reason)
    sys.exit(0)


def _load_scanner_module():
    """Load scripts/security-review-scan.py as a module (single source of rules).

    Returns the module or None on any failure (callers fail open / silent).
    """
    scanner = _scanner_path()
    if scanner is None:
        return None
    try:
        spec = importlib.util.spec_from_file_location("security_review_scan", scanner)
        if spec is None or spec.loader is None:
            return None
        mod = importlib.util.module_from_spec(spec)
        previous = sys.modules.get("security_review_scan")
        sys.modules["security_review_scan"] = mod
        try:
            spec.loader.exec_module(mod)
        except BaseException:
            if previous is None:
                sys.modules.pop("security_review_scan", None)
            else:
                sys.modules["security_review_scan"] = previous
            raise
        return mod
    except Exception:
        return None


def _edited_file_path(event: dict) -> str | None:
    """Extract the file path the Edit/Write/MultiEdit tool just wrote."""
    tool_input = event.get("tool_input") or {}
    path = tool_input.get("file_path") or tool_input.get("path")
    if isinstance(path, str) and path.strip():
        return path
    return None


def handle_post_tool_use(event: dict) -> None:
    """PostToolUse (Edit|Write|MultiEdit): advisory scan of the just-edited file.

    Mirrors Anthropic's edit-time firing so we surface the same findings at the
    same place. ADVISORY ONLY: PostToolUse runs after the tool, so it cannot block;
    it injects findings as additionalContext. The commit gate stays the only blocker.
    """
    _exit_if_disabled_by_grant(event)
    tool_name = event.get("tool_name", "")
    if tool_name not in ("Edit", "Write", "MultiEdit"):
        empty_output("PostToolUse").print_and_exit()

    path = _edited_file_path(event)
    if not path:
        empty_output("PostToolUse").print_and_exit()

    # Fast-path: check supported extension and file existence BEFORE loading the scanner module.
    ext = os.path.splitext(path.replace("\\", "/"))[1].lower()
    if ext not in _SUPPORTED_EXTENSIONS:
        empty_output("PostToolUse").print_and_exit()

    # Resolve the file against the session cwd so relative tool paths scan correctly.
    cwd = event.get("cwd") or os.environ.get("CLAUDE_PROJECT_DIR")
    abs_path = path if os.path.isabs(path) else os.path.join(cwd or os.getcwd(), path)
    if not os.path.isfile(abs_path):
        empty_output("PostToolUse").print_and_exit()

    scanner = _load_scanner_module()
    if scanner is None:
        empty_output("PostToolUse").print_and_exit()

    try:
        rules = scanner._build_rules(ext=ext)
        rules.extend(scanner._load_custom_rules(cwd or os.getcwd()))
        findings = scanner._scan_file(abs_path, rules)
    except Exception:
        # Fail open — never crash the session over an advisory scan.
        empty_output("PostToolUse").print_and_exit()

    if not findings:
        empty_output("PostToolUse").print_and_exit()

    header = (
        f"[security-review] {len(findings)} potential security finding(s) in {path} "
        f"(advisory — review or document; the commit gate blocks only HIGH/CRITICAL):"
    )
    body = _format_findings(findings)
    context_output("PostToolUse", header + "\n" + body).print_and_exit()


def main() -> None:
    # Full kill switch — disables both events.
    if os.environ.get(_DISABLE_ENV) == "1":
        if os.environ.get("CLAUDE_HOOKS_DEBUG"):
            print(f"[security-review] Disabled via {_DISABLE_ENV}=1", file=sys.stderr)
        sys.exit(0)

    raw = read_stdin(timeout=2)
    try:
        event = json.loads(raw)
    except (json.JSONDecodeError, ValueError):
        sys.exit(0)
    if not isinstance(event, dict):
        sys.exit(0)

    hook_event_name = event.get("hook_event_name", "")
    if hook_event_name == "PreToolUse":
        handle_pre_tool_use(event)
    elif hook_event_name == "PostToolUse":
        handle_post_tool_use(event)

    sys.exit(0)


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise  # Let sys.exit(0) propagate normally
    except Exception as e:
        hook_error("security-review-hook", e)
