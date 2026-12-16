#!/usr/bin/env python3
# hook-version: 1.1.0
"""PreToolUse hook: Block gh pr merge when CI checks haven't passed.

Intercepts Bash tool calls containing 'gh pr merge' and checks GitHub
Actions status before allowing the merge. Blocks if any checks are
failing or still pending.

Personal repos skip the CI wait: a repo owned by one of the user's GitHub
accounts (lib/gh_account.py: VEXJOY_GH_ACCOUNT, else the installed config)
that is not a fork. For those, tests run locally before the merge and GitHub
Actions need not pass. Every other repo (work orgs, forks, or a repo the
lookup cannot classify) keeps the full CI gate. Merge conflicts and
--admin/--force stay blocked everywhere. Set VEXJOY_PERSONAL_REPO_CI=require
to keep the CI gate on personal repos too.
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
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "lib"))
from bypass import bypass_hint, bypass_source, gated_by_regex, inline_bypass_check
from gh_account import configured_accounts
from hook_utils import deny_tool_use, record_governance
from stdin_timeout import read_stdin

_MERGE_RE = re.compile(r"\bgh(?:\.exe)?\b(?:\s+[^\s;&|]+)*\s+pr\s+merge\b", re.IGNORECASE)
# Tokens that end a simple command segment.
_SEGMENT_END = frozenset({"&&", "||", ";", "|", "&", "\n", "(", ")"})
# Merge flags that take a value; the value is never the PR number or another flag.
_VALUE_FLAGS = frozenset(
    {
        "-t",
        "--subject",
        "-b",
        "--body",
        "-F",
        "--body-file",
        "-A",
        "--author-email",
        "--match-head-commit",
        "-R",
        "--repo",
    }
)
# Global `gh` flags that take a separate argument before `pr` / `merge`.
_GH_GLOBAL_VALUE_FLAGS = frozenset({"-R", "--repo"})
_PULL_URL_RE = re.compile(r"https?://[^/\s]+/([^/\s]+/[^/\s]+)/pull/(\d+)")
_PULL_PATH_RE = re.compile(r"/pull/(\d+)")

_BYPASS_ENV = "CI_MERGE_GATE_BYPASS"
_GATED = gated_by_regex(_MERGE_RE)

_UNSAFE_SHELL_RE = re.compile(r"\$\(|`|(?<!\w)\$\w|\"\$|'\$|(?<!\w)eval\b|(?<!\w)bash\s+-c\b")

_BARE_REDIRECTS = frozenset({">", ">>", "<", "2>", "2>>", "&>", ">&"})

_REDIRECT_START_RE = re.compile(r"^(\d*[<>]|[<>]{2}|&>|>&)")


def _is_redirect(tok: str) -> bool:
    """True when *tok* is a shell redirection operator or a fused redirect+target."""
    if tok in _BARE_REDIRECTS or tok in ("<<", "<<<"):
        return True
    # Fused forms: >file, >>file, 2>file, 2>&1, &>file, >&file, N>file
    return bool(_REDIRECT_START_RE.match(tok))


def _split_segments(command: str) -> list[list[str]]:
    """Tokenize *command* into per-simple-command argv lists using shlex.

    Raises ValueError on unbalanced quotes so callers can fall back safely.
    """
    import shlex

    from git_cmd import _WIN_PATH_RE

    escaped = _WIN_PATH_RE.sub(lambda m: m.group(0).replace("\\", "\\\\"), command)
    lex = shlex.shlex(escaped, posix=True, punctuation_chars=True)
    lex.whitespace = " \t\r"
    lex.whitespace_split = True
    lex.commenters = ""  # `#55` is a PR selector, not a comment
    segments: list[list[str]] = []
    current: list[str] = []
    for tok in lex:
        if tok in _SEGMENT_END or (tok and set(tok) <= set(";&|()\n")):
            if current:
                segments.append(current)
                current = []
        else:
            current.append(tok)
    if current:
        segments.append(current)
    return segments


def _strip_wrappers(seg: list[str]) -> list[str]:
    """Strip leading env assignments and trivial wrappers (`env`, `command`, `builtin`)."""
    i = 0
    while i < len(seg):
        tok = seg[i]
        if tok in ("command", "builtin"):
            i += 1
            while i < len(seg) and seg[i].startswith("-"):
                i += 1
            continue
        if tok == "env":
            i += 1
            while i < len(seg) and (seg[i].startswith("-") or ("=" in seg[i] and not seg[i].startswith("="))):
                i += 1
            continue
        if "=" in tok and not tok.startswith(("=", "-")):
            key = tok.split("=", 1)[0]
            if key.replace("_", "").isalnum():
                i += 1
                continue
        break
    return seg[i:]


def _resolve_cwd(base: str | None, target: str) -> str | None:
    """Resolve a `cd <target>` against *base*, ignoring unresolvable expansions."""
    if not target or "$" in target or "`" in target:
        return base
    from git_cmd import normalize_bash_path

    expanded = normalize_bash_path(os.path.expanduser(target))
    if os.path.isabs(expanded) or re.match(r"^[A-Za-z]:[/\\]", expanded):
        return expanded
    if base:
        return os.path.normpath(os.path.join(base, expanded))
    return expanded


def _parse_merge_invocations(command: str, base_cwd: str | None = None, *, _depth: int = 0) -> list[dict[str, object]]:
    """Return parsed `gh ... pr merge` invocations with repo, args, and effective cwd.

    Handles optional flags before `pr` or `merge` (e.g. `gh -R owner/repo pr merge`),
    tabs/multiple spaces, chained `cd <dir> &&`, and `sh -c` / `bash -c` / `eval` wrappers.
    Raises ValueError if shlex cannot tokenize *command*.
    """
    if _depth > 4:
        return []
    segments = _split_segments(command)
    current_cwd = base_cwd or None
    invocations: list[dict[str, object]] = []

    for raw_seg in segments:
        seg = _strip_wrappers(raw_seg)
        if not seg:
            continue
        cmd_name = seg[0].replace("\\", "/").rsplit("/", 1)[-1].lower()
        cmd_base = cmd_name.removesuffix(".exe")

        if cmd_base == "cd" and len(seg) >= 2:
            current_cwd = _resolve_cwd(current_cwd, seg[1])
            continue

        # Unwrap `eval "..."` / `eval gh pr merge ...` payloads recursively.
        if cmd_base == "eval":
            inner = " ".join(seg[1:]).strip()
            if inner:
                try:
                    invocations.extend(_parse_merge_invocations(inner, base_cwd=current_cwd, _depth=_depth + 1))
                except ValueError:
                    if _MERGE_RE.search(inner):
                        raise
            continue

        # Unwrap `bash -c "..."` / `sh -c "..."` / `zsh -c "..."`.
        if cmd_base in ("bash", "sh", "zsh", "dash"):
            for idx, tok in enumerate(seg[1:], start=1):
                if (
                    tok in ("-c", "--command")
                    or (tok.startswith("-") and not tok.startswith("--") and tok.endswith("c"))
                ) and idx + 1 < len(seg):
                    inner = seg[idx + 1]
                    try:
                        invocations.extend(_parse_merge_invocations(inner, base_cwd=current_cwd, _depth=_depth + 1))
                    except ValueError:
                        if _MERGE_RE.search(inner):
                            raise
                    break
            continue

        if cmd_base != "gh":
            continue

        # Match `gh [flags] pr [flags] merge [args...]`.
        repo: str | None = None
        i = 1
        seen_pr = False
        seen_merge = False
        while i < len(seg):
            tok = seg[i]
            if tok in _GH_GLOBAL_VALUE_FLAGS and i + 1 < len(seg):
                repo = seg[i + 1]
                i += 2
                continue
            if tok.startswith("--repo="):
                repo = tok[len("--repo=") :]
                i += 1
                continue
            if tok.startswith("-R") and len(tok) > 2:
                repo = tok[2:]
                i += 1
                continue
            if tok.startswith("-"):
                i += 1
                continue
            if not seen_pr:
                if tok == "pr":
                    seen_pr = True
                    i += 1
                    continue
                break
            if tok == "merge":
                seen_merge = True
                i += 1
                break
            break

        if seen_merge:
            invocations.append(
                {
                    "pre_repo": repo,
                    "args": seg[i:],
                    "cwd": current_cwd,
                }
            )

    return invocations


def _parse_merge_args(args: list[str], pre_repo: str | None = None) -> tuple[str | None, str | None, set[str]]:
    """Extract `(pr_number, repo, flags)` from tokens after `gh ... pr merge`."""
    pr_number: str | None = None
    repo: str | None = pre_repo
    flags: set[str] = set()

    skip_next_flag: str | None = None
    skip_redirect_target = False
    i = 0
    while i < len(args):
        tok = args[i]
        if skip_redirect_target:
            skip_redirect_target = False
            i += 1
            continue
        # Drop fd digit immediately before a redirect operator (`2>&1`, `2>/dev/null`).
        if tok.isdigit() and i + 1 < len(args) and _is_redirect(args[i + 1]):
            i += 1
            continue
        if _is_redirect(tok):
            if tok in _BARE_REDIRECTS:
                skip_redirect_target = True
            i += 1
            continue
        if skip_next_flag is not None:
            if skip_next_flag in ("-R", "--repo"):
                repo = tok
            skip_next_flag = None
            i += 1
            continue
        if tok.startswith("--repo="):
            repo = tok[len("--repo=") :]
            i += 1
            continue
        if tok.startswith("-R") and len(tok) > 2:
            repo = tok[2:]
            i += 1
            continue
        if tok.startswith("--"):
            if tok in _VALUE_FLAGS:
                skip_next_flag = tok
            else:
                flags.add(tok)
            i += 1
            continue
        if tok.startswith("-"):
            if tok in _VALUE_FLAGS:
                skip_next_flag = tok
            i += 1
            continue
        # First positional argument is the PR selector.
        if pr_number is None:
            if tok.lstrip("#").isdigit():
                pr_number = tok.lstrip("#")
            else:
                url_m = _PULL_URL_RE.search(tok)
                if url_m:
                    if not repo:
                        repo = url_m.group(1)
                    pr_number = url_m.group(2)
                else:
                    path_m = _PULL_PATH_RE.search(tok)
                    if path_m:
                        pr_number = path_m.group(1)
        i += 1

    return pr_number, repo, flags


def extract_pr_number(command: str) -> str | None:
    """Return the PR number from the first merge command's argument list.

    Returns None when no numeric or URL selector is given (the caller then
    falls back to the current branch).
    """
    try:
        invocations = _parse_merge_invocations(command)
    except ValueError:
        invocations = []
    if invocations:
        pr_number, _, _ = _parse_merge_args(invocations[0]["args"], invocations[0]["pre_repo"])  # type: ignore[arg-type]
        return pr_number
    return None


def _merge_segment_flags(command: str) -> set[str]:
    """Return the set of flag tokens found in every ``gh ... pr merge`` segment.

    Parses each segment with shlex so that a flag inside quoted text (the value
    of ``--body``, ``--subject``, etc.) is not mistaken for a real flag.
    Redirect operators and their targets are skipped. On a parse error, or when
    the command contains shell constructs that could hide a flag (``$()``,
    backticks, ``eval``, variable expansions), falls back to ``command.split()``
    so that every currently blocked case stays blocked.
    """
    fallback = {t.rstrip("\"'") for t in command.split() if t.startswith("--")}
    try:
        invocations = _parse_merge_invocations(command)
    except ValueError:
        return fallback
    if not invocations:
        return set()
    flags: set[str] = set()
    for inv in invocations:
        args: list[str] = inv["args"]  # type: ignore[assignment]
        # Check for shell expansions inside the merge arguments that could hide a flag.
        if any(_UNSAFE_SHELL_RE.search(tok) for tok in args):
            return fallback
        _, _, seg_flags = _parse_merge_args(args, inv["pre_repo"])  # type: ignore[arg-type]
        flags.update(seg_flags)
    return flags


_FALSE_BOOL_VALUES = frozenset({"false", "0", "f", "no", "off"})


def _is_bool_flag_enabled(flags: set[str], flag: str) -> bool:
    """True if *flag* is present bare (`--admin`) or with a non-false `=value` (`--admin=true`)."""
    if flag in flags:
        return True
    prefix = f"{flag}="
    for tok in flags:
        if tok.startswith(prefix):
            val = tok[len(prefix) :].strip().lower()
            if val not in _FALSE_BOOL_VALUES:
                return True
    return False


def _check_merge_state(
    pr_number: str,
    repo_args: list[str],
    run_cwd: str | None,
    command: str,
) -> None:
    """Block merge on DIRTY/CONFLICTING state and warn on BEHIND.

    Degrades gracefully when ``gh pr view`` fails or returns non-object JSON so
    older stubs or transient CLI errors do not cause false-positive blocks.
    """
    try:
        state_res = subprocess.run(
            ["gh", "pr", "view", pr_number, "--json", "mergeStateStatus,mergeable", *repo_args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            cwd=run_cwd,
            timeout=8,
        )
    except (subprocess.TimeoutExpired, FileNotFoundError):
        print(
            "[ci-merge-gate] WARNING: Could not check PR mergeStateStatus (gh not available or timeout).",
            file=sys.stderr,
        )
        return

    if state_res.returncode != 0:
        return

    try:
        pr_state = json.loads(state_res.stdout)
    except json.JSONDecodeError:
        return
    if not isinstance(pr_state, dict):
        return

    merge_state = str(pr_state.get("mergeStateStatus") or "").upper()
    mergeable = str(pr_state.get("mergeable") or "").upper()

    if merge_state == "DIRTY" or mergeable == "CONFLICTING":
        detail = merge_state if merge_state == "DIRTY" else mergeable
        print(f"[ci-merge-gate] BLOCKED: PR #{pr_number} has merge conflicts ({detail}).", file=sys.stderr)
        record_governance(
            "approval_requested",
            hook_name="ci-merge-gate",
            tool_name="Bash",
            hook_phase="pre",
            severity="medium",
            blocked=True,
            command=command,
        )
        _deny(
            command,
            f"PR #{pr_number} has merge conflicts ({detail}). Rebase or resolve conflicts before merging.",
        )
        sys.exit(0)

    if merge_state == "BEHIND":
        print(
            f"[ci-merge-gate] WARNING: PR #{pr_number} is BEHIND its base branch. "
            "Consider updating from base before merging.",
            file=sys.stderr,
        )


_PERSONAL_CI_ENV = "VEXJOY_PERSONAL_REPO_CI"


def _personal_repo(repo: str | None, run_cwd: str | None) -> tuple[bool, str]:
    """Return (is_personal, reason). Personal = owned by a configured account and not a fork.

    Anything the lookup cannot confirm counts as not personal, so the CI gate stays on.
    """
    if os.environ.get(_PERSONAL_CI_ENV, "").strip().lower() == "require":
        return False, f"{_PERSONAL_CI_ENV}=require"
    accounts = {a.lower() for a in configured_accounts()}
    if not accounts:
        return False, "no configured GitHub account"
    try:
        res = subprocess.run(
            ["gh", "repo", "view", *([repo] if repo else []), "--json", "nameWithOwner,isFork"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            cwd=run_cwd,
            timeout=8,
        )
    except (subprocess.TimeoutExpired, FileNotFoundError):
        return False, "repo lookup failed"
    if res.returncode != 0:
        return False, "repo lookup failed"
    try:
        info = json.loads(res.stdout)
    except json.JSONDecodeError:
        return False, "repo lookup unparseable"
    if not isinstance(info, dict):
        return False, "repo lookup unparseable"
    slug = str(info.get("nameWithOwner") or "")
    login = slug.split("/", 1)[0].lower() if "/" in slug else ""
    if info.get("isFork") is not False:
        return False, "fork or unknown fork status"
    if login not in accounts:
        return False, f"account {login or 'unknown'} is not a configured account"
    return True, f"account {login}, not a fork"


def _deny(command: str, reason: str) -> None:
    """Deny with the no-restart override hint, and say why an inline prefix was ignored."""
    reason += "\n" + bypass_hint(_BYPASS_ENV, bash=True)
    why_not = inline_bypass_check(command, _BYPASS_ENV, _GATED)[1]
    if why_not:
        reason += "\n" + why_not
    deny_tool_use("PreToolUse", reason)


def main() -> None:
    if os.environ.get(_BYPASS_ENV) == "1":
        if os.environ.get("CLAUDE_HOOKS_DEBUG"):
            print("[ci-merge-gate] Bypassed via CI_MERGE_GATE_BYPASS=1", file=sys.stderr)
        sys.exit(0)

    data = json.loads(read_stdin(timeout=2))

    # tool_name filter removed — matcher "Bash" in settings.json prevents
    # this hook from spawning for non-Bash tools.

    command = data.get("tool_input", {}).get("command", "")
    if not command:
        return
    cmd_lower = command.lower()
    if "gh" not in cmd_lower or "merge" not in cmd_lower:
        return

    base_cwd = data.get("cwd") if isinstance(data.get("cwd"), str) else None
    try:
        invocations = _parse_merge_invocations(command, base_cwd=base_cwd)
    except ValueError:
        # Unbalanced quotes: fall back to regex detection to fail safe on --admin/--force.
        if not _MERGE_RE.search(command):
            return
        invocations = []
    else:
        if not invocations:
            return

    # Inline prefix on every merge segment, or a session grant (env exits above).
    via = bypass_source(_BYPASS_ENV, command, _GATED, session_id=data.get("session_id"))
    if via:
        if os.environ.get("CLAUDE_HOOKS_DEBUG"):
            print(f"[ci-merge-gate] Bypassed via CI_MERGE_GATE_BYPASS=1 ({via})", file=sys.stderr)
        record_governance(
            "hook_bypass",
            hook_name="ci-merge-gate",
            tool_name="Bash",
            hook_phase="pre",
            severity="medium",
            blocked=False,
            event=data,
            command=command,
            sub_rule=via,
        )
        sys.exit(0)

    merge_flags = _merge_segment_flags(command)

    # --- Block --admin before any CI check ---
    if _is_bool_flag_enabled(merge_flags, "--admin"):
        if os.environ.get("ALLOW_ADMIN_MERGE") == "1":
            print("[ci-merge-gate] WARNING: --admin override allowed via ALLOW_ADMIN_MERGE=1", file=sys.stderr)
        else:
            print("[ci-merge-gate] BLOCKED: --admin bypasses branch protection", file=sys.stderr)
            _deny(command, "Use of --admin bypasses CI checks. Remove --admin and wait for CI to pass.")
            sys.exit(0)

    # --- Block --force before any CI check ---
    if _is_bool_flag_enabled(merge_flags, "--force"):
        if os.environ.get("ALLOW_FORCE_MERGE") == "1":
            print("[ci-merge-gate] WARNING: --force override allowed via ALLOW_FORCE_MERGE=1", file=sys.stderr)
        else:
            print("[ci-merge-gate] BLOCKED: --force bypasses merge safeguards", file=sys.stderr)
            _deny(command, "Use of --force bypasses merge safeguards. Remove --force and merge normally.")
            sys.exit(0)

    # Verify CI status for every merge invocation (or a single fallback entry on parse failure).
    targets = invocations or [{"pre_repo": None, "args": [], "cwd": base_cwd}]
    for inv in targets:
        pr_number, repo, inv_flags = _parse_merge_args(inv["args"], inv["pre_repo"])  # type: ignore[arg-type]
        if _is_bool_flag_enabled(inv_flags, "--disable-auto") and not _is_bool_flag_enabled(inv_flags, "--auto"):
            print("[ci-merge-gate] Allowing --disable-auto without CI gate.", file=sys.stderr)
            continue
        effective_cwd: str | None = inv["cwd"]  # type: ignore[assignment]
        run_cwd = effective_cwd if (effective_cwd and os.path.isdir(effective_cwd)) else None
        repo_args = ["-R", repo] if repo else []

        if not pr_number:
            # No PR number found — might be merging current branch PR
            # Try to get it from current branch
            try:
                result = subprocess.run(
                    ["gh", "pr", "view", "--json", "number", "--jq", ".number", *repo_args],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    cwd=run_cwd,
                    timeout=8,
                )
                if result.returncode == 0 and result.stdout.strip().isdigit():
                    pr_number = result.stdout.strip()
            except (subprocess.TimeoutExpired, FileNotFoundError):
                pass

        if not pr_number:
            # Can't determine PR number — let this invocation through with a warning
            print("[ci-merge-gate] WARNING: Could not determine PR number. Skipping CI check.", file=sys.stderr)
            continue

        personal, why = _personal_repo(repo, run_cwd)
        if personal:
            # Personal repo: tests ran locally; GitHub Actions need not pass.
            _check_merge_state(pr_number, repo_args, run_cwd, command)
            print(
                f"[ci-merge-gate] personal repo ({why}): CI not required, local tests must pass. "
                f"Merge allowed for PR #{pr_number}.",
                file=sys.stderr,
            )
            record_governance(
                "personal_repo_ci_skip",
                hook_name="ci-merge-gate",
                tool_name="Bash",
                hook_phase="pre",
                severity="warning",
                blocked=False,
                event=data,
                command=command,
                sub_rule=why,
            )
            continue

        # Check CI status
        try:
            result = subprocess.run(
                ["gh", "pr", "checks", pr_number, "--json", "name,state,bucket", *repo_args],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                cwd=run_cwd,
                timeout=12,
            )
        except (subprocess.TimeoutExpired, FileNotFoundError):
            print(
                "[ci-merge-gate] WARNING: Could not check CI status (gh not available or timeout).",
                file=sys.stderr,
            )
            continue

        if result.returncode != 0:
            # gh pr checks failed — might be no checks configured
            if "no checks" in result.stderr.lower():
                _check_merge_state(pr_number, repo_args, run_cwd, command)
                continue
            print(
                f"[ci-merge-gate] WARNING: Could not fetch CI checks: {result.stderr.strip()}",
                file=sys.stderr,
            )
            _check_merge_state(pr_number, repo_args, run_cwd, command)
            continue

        try:
            checks = json.loads(result.stdout)
        except json.JSONDecodeError:
            print("[ci-merge-gate] WARNING: Could not parse CI check results.", file=sys.stderr)
            continue

        # bucket field values: pass, fail, pending, skipping, cancel
        failing = [c for c in checks if c.get("bucket") == "fail"]
        cancelled = [c for c in checks if c.get("bucket") == "cancel"]
        pending = [c for c in checks if c.get("bucket") == "pending"]

        if failing:
            names = ", ".join(c["name"] for c in failing)
            print(f"[ci-merge-gate] BLOCKED: CI checks failing: {names}", file=sys.stderr)
            print(f"[ci-merge-gate] Fix the failing checks before merging PR #{pr_number}.", file=sys.stderr)
            record_governance(
                "approval_requested",
                hook_name="ci-merge-gate",
                tool_name="Bash",
                hook_phase="pre",
                severity="medium",
                blocked=True,
                command=command,
            )
            _deny(
                command,
                f"CI checks are failing for PR #{pr_number}: {names}. Fix the failing checks before merging.",
            )
            sys.exit(0)

        if cancelled:
            names = ", ".join(c["name"] for c in cancelled)
            print(f"[ci-merge-gate] BLOCKED: CI checks cancelled: {names}", file=sys.stderr)
            print(f"[ci-merge-gate] Re-run cancelled checks before merging PR #{pr_number}.", file=sys.stderr)
            record_governance(
                "approval_requested",
                hook_name="ci-merge-gate",
                tool_name="Bash",
                hook_phase="pre",
                severity="medium",
                blocked=True,
                command=command,
            )
            _deny(
                command,
                f"CI checks were cancelled for PR #{pr_number}: {names}. "
                "Re-run cancelled checks and wait for them to pass before merging.",
            )
            sys.exit(0)

        if pending:
            names = ", ".join(c["name"] for c in pending)
            print(f"[ci-merge-gate] BLOCKED: CI checks still running: {names}", file=sys.stderr)
            print(f"[ci-merge-gate] Wait for checks to complete before merging PR #{pr_number}.", file=sys.stderr)
            record_governance(
                "approval_requested",
                hook_name="ci-merge-gate",
                tool_name="Bash",
                hook_phase="pre",
                severity="medium",
                blocked=True,
                command=command,
            )
            _deny(
                command,
                f"CI checks are still running for PR #{pr_number}: {names}. "
                "Wait for all checks to complete before merging.",
            )
            sys.exit(0)

        # Check PR mergeStateStatus / mergeable before approving merge
        _check_merge_state(pr_number, repo_args, run_cwd, command)

        # All checks passed
        # PreToolUse stdout is protocol-only. Human-readable diagnostics must use
        # stderr or Codex's adapter will reject an otherwise allowed invocation.
        print(f"[ci-merge-gate] CI checks passed for PR #{pr_number}. Merge allowed.", file=sys.stderr)


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise  # Let sys.exit(0) propagate normally
    except Exception as e:
        print(f"[ci-merge-gate] HOOK-CRASH: {type(e).__name__}: {e}", file=sys.stderr)
    finally:
        sys.exit(0)  # Fail-open: crashed hook must never block tools
