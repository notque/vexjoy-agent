#!/usr/bin/env python3
# hook-version: 1.2.0
"""PreToolUse hook: Block a PR merge when CI checks haven't passed.

Intercepts Bash tool calls that merge a PR and checks GitHub Actions status
before allowing the merge. Blocks if any checks are failing or still pending.
A merge is `gh pr merge`, a `gh api` PUT to `pulls/N/merge`, or a
`gh api graphql` mergePullRequest / enablePullRequestAutoMerge mutation.

Personal repos skip the CI wait: a repo owned by one of the user's GitHub
accounts (lib/gh_account.py: VEXJOY_GH_ACCOUNT, else the installed config)
that is not a fork. For those, tests run locally before the merge and GitHub
Actions need not pass. Every other repo (work orgs, forks, or a repo the
lookup cannot classify) keeps the full CI gate. Merge conflicts and
--admin/--force stay blocked everywhere. Set VEXJOY_PERSONAL_REPO_CI=require
to keep the CI gate on personal repos too.

When the gate cannot read the checks (gh missing, timeout, unknown PR number,
failed or unparseable query), it denies the merge on every repo that is not
personal and records the reason code as the governance sub_rule. "No checks
configured" stays allowed.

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
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "lib"))
from bypass import bypass_hint, bypass_source, inline_bypass_check, strip_heredocs
from gh_account import configured_accounts
from hook_utils import deny_tool_use, hook_error, record_governance
from stdin_timeout import read_stdin

_MERGE_RE = re.compile(r"\bgh(?:\.exe)?\b(?:\s+[^\s;&|]+)*\s+pr\s+merge\b", re.IGNORECASE)
_MUTATION_RE = re.compile(r"\b(?:mergePullRequest|enablePullRequestAutoMerge)\s*\(")
# Raw-text form, for commands and nested payloads that cannot be tokenized.
_API_MERGE_RE = re.compile(
    r"\bgh(?:\.exe)?\s[\s\S]*?\bapi\s[\s\S]*?"
    r"(?:\bpulls/[^/\s]+/merge\b|\b(?:mergePullRequest|enablePullRequestAutoMerge)\s*\()"
)
_API_PULL_MERGE_RE = re.compile(r"(?:^|/)pulls/([^/?#]+)/merge/?(?:[?#]|$)")
_API_REPO_RE = re.compile(r"(?:^|/)repos/([^/?#]+/[^/?#]+)/pulls/")
# gh placeholders that stand for the repo in the working directory: {name}/{name} or :name/:name.
_API_CWD_REPO_RE = re.compile(r"\{\w+\}/\{\w+\}|:\w+/:\w+")
# `gh api` flags that take a value, mapped to what the gate keeps ("" = skip the value).
_API_SHORT_FLAGS = {"X": "method", "f": "field", "F": "field", "H": "", "q": "", "t": "", "p": ""}
_API_LONG_FLAGS = {
    "--method": "method",
    "--field": "field",
    "--raw-field": "field",
    "--input": "input",
    "--hostname": "hostname",
    "--header": "",
    "--jq": "",
    "--template": "",
    "--preview": "",
    "--cache": "",
}
_QUERY_FILE_MAX = 262_144
_NODE_QUERY = "query($id:ID!){node(id:$id){... on PullRequest{number repository{nameWithOwner}}}}"
_SHELL_WORD_RE = re.compile(r"\b(?:ba|z|da)?sh\b|\beval\b")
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


def _mentions_merge(text: str) -> bool:
    """True when raw *text* holds a `gh pr merge` or `gh api` merge command."""
    return bool(_MERGE_RE.search(text) or _API_MERGE_RE.search(text))


def _parse_api_args(args: list[str]) -> tuple[dict[str, list[str]], list[str]]:
    """Split the tokens after `gh api` into kept flag values and positionals."""
    values: dict[str, list[str]] = {"method": [], "field": [], "input": [], "hostname": []}
    positionals: list[str] = []
    i = 0
    while i < len(args):
        tok = args[i]
        i += 1
        if tok.startswith("--"):
            name, sep, value = tok.partition("=")
            kind = _API_LONG_FLAGS.get(name)
        elif tok.startswith("-") and len(tok) > 1:
            short = tok[1:].lstrip("i")  # -i takes no value and can be fused: -iXPUT
            kind = _API_SHORT_FLAGS.get(short[:1])
            value = short[1:].removeprefix("=")
            sep = value
        else:
            positionals.append(tok)
            continue
        if kind is None:
            continue
        if not sep:
            if i >= len(args):
                break
            value = args[i]
            i += 1
        if kind:
            values[kind].append(value)
    return values, positionals


def _graphql_text(values: dict[str, list[str]], cwd: str | None, outer: str) -> str:
    """The GraphQL request text: inline fields, readable query files, and *outer* when it comes from elsewhere."""
    parts = list(values["field"])
    sources = [f.split("=@", 1)[1] for f in values["field"] if "=@" in f] + values["input"]
    for source in sources:
        path = _resolve_cwd(cwd, source)
        try:
            if source == "-" or path is None:
                raise OSError("stdin")
            with open(path, encoding="utf-8", errors="replace") as handle:
                parts.append(handle.read(_QUERY_FILE_MAX))
        except OSError:
            # stdin, or a file this same command writes: the text can only be in the command.
            parts.append(outer)
    return "\n".join(parts)


def _graphql_pr_ids(text: str, fields: list[str]) -> list[str | None]:
    """Node ids of the PRs the mutation names; None stands for one the gate cannot read."""
    ids: list[str | None] = []
    for m in re.finditer(r"""pullRequestId\\*["']?\s*:\s*(?:\\*["']([\w=+/-]+)\\*["']|\$(\w+))""", text):
        node_id, variable = m.groups()
        if variable:
            value = re.search(rf"""^{variable}=(\S+)$""", "\n".join(fields), re.MULTILINE) or re.search(
                rf"""["']{variable}\\*["']\s*:\s*\\*["']([\w=+/-]+)""", text
            )
            node_id = value.group(1) if value else None
        ids.append(node_id)
    ids.extend(f.split("[pullRequestId]=", 1)[1] for f in fields if "[pullRequestId]=" in f)
    ids = [n if n and re.fullmatch(r"[\w=+/-]+", n) else None for n in ids]
    return list(dict.fromkeys(ids)) or [None]


def _parse_api_merge(args: list[str], cwd: str | None, outer: str) -> list[dict[str, object]]:
    """Return merge invocations for the tokens after `gh api`; empty for any other call.

    Entries carry ``api`` (never resolve the PR from the current branch), and
    ``node_id`` for a GraphQL mutation, which names neither number nor repo.
    """
    values, positionals = _parse_api_args(args)
    host = values["hostname"][-1] if values["hostname"] else None

    if "graphql" in positionals or "/graphql" in positionals:
        text = _graphql_text(values, cwd, outer)
        if not _MUTATION_RE.search(text):
            return []
        return [
            {"pre_repo": None, "args": [], "cwd": cwd, "api": True, "node_id": node_id, "host": host}
            for node_id in _graphql_pr_ids(text, values["field"])
        ]

    method = values["method"][-1] if values["method"] else "GET"
    if method.upper() != "PUT" and not _UNSAFE_SHELL_RE.search(method) and "$" not in method:
        return []  # GET on this endpoint only reads whether the PR is merged
    found: list[dict[str, object]] = []
    for endpoint in positionals:
        m = _API_PULL_MERGE_RE.search(endpoint)
        if not m:
            continue
        repo_m = _API_REPO_RE.search(endpoint)
        # An endpoint with no readable owner/repo keeps its own text, which no repo lookup accepts.
        repo: str | None = repo_m.group(1) if repo_m else endpoint
        if _API_CWD_REPO_RE.fullmatch(repo):
            repo = None
        elif host and repo_m:
            repo = f"{host}/{repo}"
        number = m.group(1)
        found.append({"pre_repo": repo, "args": [number] if number.isdigit() else [], "cwd": cwd, "api": True})
    return found


def _gated(words: list[str]) -> bool:
    """Inline-bypass predicate: True for a segment that merges a PR."""
    joined = " ".join(words)
    if _MERGE_RE.search(joined):
        return True
    if words and words[0].replace("\\", "/").rsplit("/", 1)[-1].lower().removesuffix(".exe") == "gh":
        return "api" in words and bool(_parse_api_merge(words[words.index("api") + 1 :], None, joined))
    return bool(_API_MERGE_RE.search(joined))


def _parse_merge_invocations(
    command: str, base_cwd: str | None = None, *, _depth: int = 0, _outer: str | None = None
) -> list[dict[str, object]]:
    """Return parsed merge invocations (`gh ... pr merge`, `gh api`) with repo, args, and effective cwd.

    Handles optional flags before `pr` or `merge` (e.g. `gh -R owner/repo pr merge`),
    tabs/multiple spaces, chained `cd <dir> &&`, and `sh -c` / `bash -c` / `eval` wrappers.
    ``_outer`` is the whole command, searched when a GraphQL body is piped in.
    Raises ValueError if shlex cannot tokenize *command*.
    """
    if _depth > 4:
        return []
    outer = command if _outer is None else _outer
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
                    invocations.extend(
                        _parse_merge_invocations(inner, base_cwd=current_cwd, _depth=_depth + 1, _outer=outer)
                    )
                except ValueError:
                    if _mentions_merge(inner):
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
                        invocations.extend(
                            _parse_merge_invocations(inner, base_cwd=current_cwd, _depth=_depth + 1, _outer=outer)
                        )
                    except ValueError:
                        if _mentions_merge(inner):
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
                if tok == "api":
                    invocations.extend(_parse_api_merge(seg[i + 1 :], current_cwd, outer))
                    break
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


def _parse_merge_args(
    args: list[str], pre_repo: str | None = None
) -> tuple[str | None, str | None, set[str], str | None]:
    """Extract `(pr_number, repo, flags, selector)` from tokens after `gh ... pr merge`.

    ``selector`` is the first positional when it is not a number or URL: a branch
    name, or a shell expansion the gate cannot read.
    """
    pr_number: str | None = None
    selector: str | None = None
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
        if pr_number is None and selector is None:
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
                    else:
                        selector = tok
        i += 1

    return pr_number, repo, flags, selector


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
        pr_number, _, _, _ = _parse_merge_args(invocations[0]["args"], invocations[0]["pre_repo"])  # type: ignore[arg-type]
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
        _, _, seg_flags, _ = _parse_merge_args(args, inv["pre_repo"])  # type: ignore[arg-type]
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


def _lookup_node(node_id: str, host: str | None, run_cwd: str | None) -> tuple[str, str] | None:
    """Return (PR number, owner/repo) for a GraphQL node id, or None when the lookup fails."""
    host_args = ["--hostname", host] if host else []
    try:
        res = subprocess.run(
            ["gh", "api", "graphql", *host_args, "-f", f"id={node_id}", "-f", f"query={_NODE_QUERY}"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            cwd=run_cwd,
            timeout=3,
        )
        node = json.loads(res.stdout)["data"]["node"] if res.returncode == 0 else {}
        number, slug = str(node["number"]), str(node["repository"]["nameWithOwner"])
    except (subprocess.TimeoutExpired, FileNotFoundError, ValueError, KeyError, TypeError):
        return None
    return (number, f"{host}/{slug}" if host else slug) if number.isdigit() and "/" in slug else None


def _deny_unverified(command: str, data: dict, code: str, reason: str) -> None:
    """Deny a merge whose checks could not be read, record *code*, and exit."""
    print(f"[ci-merge-gate] BLOCKED ({code}): {reason}", file=sys.stderr)
    record_governance(
        "approval_requested",
        hook_name="ci-merge-gate",
        tool_name="Bash",
        hook_phase="pre",
        severity="medium",
        blocked=True,
        event=data,
        command=command,
        sub_rule=code,
    )
    _deny(command, f"{reason} Only a confirmed personal repo merges without readable, passing CI checks ({code}).")
    sys.exit(0)


def _deny(command: str, reason: str) -> None:
    """Deny with the no-restart override hint, and say why an inline prefix was ignored."""
    reason += "\n" + bypass_hint(_BYPASS_ENV, bash=True)
    why_not = inline_bypass_check(command, _BYPASS_ENV, _gated)[1]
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
    if "gh" not in cmd_lower or ("merge" not in cmd_lower and "graphql" not in cmd_lower):
        return
    # The shell joins continued lines; the tokenizer would split the command there.
    command = re.sub(r"\\\r?\n", "", command)

    base_cwd = data.get("cwd") if isinstance(data.get("cwd"), str) else None
    text_only = False  # the merge text sits in a heredoc body that no shell runs
    try:
        invocations = _parse_merge_invocations(command, base_cwd=base_cwd)
    except ValueError:
        # Unbalanced quotes: fall back to regex detection to fail safe on --admin/--force.
        if not _mentions_merge(command):
            return
        stripped = strip_heredocs(command)
        try:
            invocations = _parse_merge_invocations(stripped, base_cwd=base_cwd, _outer=command)
            text_only = not invocations and not _SHELL_WORD_RE.search(stripped)
        except ValueError:
            invocations = []
    else:
        if not invocations:
            return

    # Inline prefix on every merge segment, or a session grant (env exits above).
    via = bypass_source(_BYPASS_ENV, command, _gated, session_id=data.get("session_id"))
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
    targets = invocations or ([] if text_only else [{"pre_repo": None, "args": [], "cwd": base_cwd}])
    for inv in targets:
        pr_number, repo, inv_flags, selector = _parse_merge_args(inv["args"], inv["pre_repo"])  # type: ignore[arg-type]
        if _is_bool_flag_enabled(inv_flags, "--disable-auto") and not _is_bool_flag_enabled(inv_flags, "--auto"):
            print("[ci-merge-gate] Allowing --disable-auto without CI gate.", file=sys.stderr)
            continue
        effective_cwd: str | None = inv["cwd"]  # type: ignore[assignment]
        run_cwd = effective_cwd if (effective_cwd and os.path.isdir(effective_cwd)) else None
        repo_known = True
        if "node_id" in inv:
            node_id = inv["node_id"]
            found = _lookup_node(str(node_id), inv["host"], run_cwd) if node_id else None  # type: ignore[arg-type]
            repo_known = found is not None
            if found:
                pr_number, repo = found
        repo_args = ["-R", repo] if repo else []

        if not pr_number and not inv.get("api") and not (selector and re.search(r"[$`]", selector)):
            # No PR number: ask gh for the named branch's PR, or the current branch's.
            try:
                result = subprocess.run(
                    [
                        "gh",
                        "pr",
                        "view",
                        *([selector] if selector else []),
                        "--json",
                        "number",
                        "--jq",
                        ".number",
                        *repo_args,
                    ],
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

        # Without the PR's own repo, the one in the working directory proves nothing.
        personal, why = _personal_repo(repo, run_cwd) if repo_known else (False, "PR repo unknown")

        if not pr_number:
            if personal:
                print("[ci-merge-gate] WARNING: Could not determine PR number. Skipping CI check.", file=sys.stderr)
                continue
            _deny_unverified(
                command,
                data,
                "pr-number-unknown",
                f"Could not determine PR number, so its CI checks were not read ({why}). "
                "Name the PR: `gh pr merge <number> -R OWNER/REPO`.",
            )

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
        except (subprocess.TimeoutExpired, FileNotFoundError) as exc:
            timed_out = isinstance(exc, subprocess.TimeoutExpired)
            _deny_unverified(
                command,
                data,
                "checks-timeout" if timed_out else "gh-missing",
                f"Could not check CI status for PR #{pr_number}: "
                + ("`gh pr checks` timed out. Retry." if timed_out else "`gh` is not on PATH. Install it."),
            )

        if result.returncode != 0:
            # gh pr checks failed — might be no checks configured
            if "no checks" in result.stderr.lower():
                _check_merge_state(pr_number, repo_args, run_cwd, command)
                continue
            _deny_unverified(
                command,
                data,
                "checks-query-failed",
                f"Could not fetch CI checks: {result.stderr.strip()[:300]} (PR #{pr_number}). "
                "Retry when `gh pr checks` works.",
            )

        try:
            checks = json.loads(result.stdout)
        except json.JSONDecodeError:
            checks = None
        if not isinstance(checks, list) or not all(isinstance(c, dict) and c.get("name") for c in checks):
            _deny_unverified(
                command,
                data,
                "checks-unparseable",
                f"Could not parse CI check results for PR #{pr_number}. Run `gh pr checks {pr_number}` and retry.",
            )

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
    exit_code = 0
    try:
        main()
    except SystemExit:
        pass  # a deny is JSON on stdout; the exit code stays 0
    except Exception as e:
        print(f"[ci-merge-gate] HOOK-CRASH: {type(e).__name__}: {e}", file=sys.stderr)
        hook_error("ci-merge-gate", e)
        # Run directly, a crashed hook must not block tools. The adapters read exit 1
        # as a failed hook and apply --failure-policy; exit 0 reads as an allow.
        exit_code = 1 if os.environ.get("VEXJOY_HOOK_RUNTIME") in ("codex", "antigravity") else 0
    sys.exit(exit_code)
