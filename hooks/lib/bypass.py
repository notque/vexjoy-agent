"""Shared hook bypass check: session env or an inline prefix on the command.

A hook bypass is a variable such as ``BRANCH_SAFETY_BYPASS=1``. It counts when:

| Source | Example | Scope |
|---|---|---|
| Session env | ``BRANCH_SAFETY_BYPASS=1 claude`` | Every call in the session |
| Inline prefix | ``BRANCH_SAFETY_BYPASS=1 git commit -m x`` | Only the shell segment it prefixes |
| Session grant | ``python3 ~/.claude/scripts/hook-bypass.py grant PLAN_GATE_BYPASS`` | This session, 10 minutes by default |

The inline prefix needs a Bash command to ride on. Hooks that gate Edit,
Write, Agent or Stop have none, so the grant gives every hook the same
no-restart override: ``scripts/hook-bypass.py`` writes
``~/.claude/state/hook-bypass/<session id>/<NAME>.json`` with an expiry, and
only hook calls from that session (the event's ``session_id``) honor it.

The inline form needs no restart. It counts only as a leading assignment word
of a shell segment (after optional ``env``, ``then``, ``do`` or other
assignments), so the name inside a quoted message, an ``echo`` argument or an
``export`` does not count. A gated command must carry the prefix on its own
segment: ``X=1 git commit && git commit`` bypasses only the first commit, so
the call as a whole is not bypassed. Unparseable input (unbalanced quotes)
never bypasses.

Bypasses stay owner-only: an agent uses one only when the owner says so for
the current task (``/home/feedgen/AGENTS.md``, "Hook Contract").
"""

from __future__ import annotations

import json
import os
import re
import time
from collections.abc import Callable
from pathlib import Path

_ASSIGN_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)=(.*)$", re.DOTALL)
_SEPARATORS = {";", "&", "&&", "|", "||", "|&", "(", ")", "\n", ";;"}
_LEADING_KEYWORDS = {"then", "do", "else", "elif", "if", "while", "until", "!", "{", "time"}
_NAME_RE = re.compile(r"^[A-Z][A-Z0-9_]*_(?:BYPASS|SKIP|DISABLE)$")
_SESSION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{7,127}$")
GRANT_MAX_MINUTES = 60
_GIT_OPTS_WITH_ARG = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path"}
_HEREDOC_RE = re.compile(r"<<-?\s*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\1")


def strip_heredocs(command: str) -> str:
    """Drop heredoc bodies so their text is not parsed as shell."""
    out: list[str] = []
    terminator: str | None = None
    for line in command.split("\n"):
        if terminator is not None:
            if line.strip() == terminator:
                terminator = None
            continue
        out.append(line)
        m = _HEREDOC_RE.search(line)
        if m:
            terminator = m.group(2)
    return "\n".join(out)


def split_segments(command: str) -> list[list[str]] | None:
    """Split a shell command into word lists, one per segment.

    Returns None when the command cannot be tokenized (fail closed).
    """
    import shlex  # lazy: hooks import this module on fast paths that never parse

    command = strip_heredocs(command)
    try:
        lex = shlex.shlex(command, posix=True, punctuation_chars=";&|()\n")
        lex.whitespace = " \t\r"
        lex.whitespace_split = True
        tokens = list(lex)
    except ValueError:
        return None
    segments: list[list[str]] = [[]]
    for tok in tokens:
        if tok in _SEPARATORS or (tok and set(tok) <= set(";&|()\n")):
            if segments[-1]:
                segments.append([])
            continue
        segments[-1].append(tok)
    return [s for s in segments if s]


def parse_segment(words: list[str]) -> tuple[dict[str, str], list[str]]:
    """Return (leading assignments, remaining command words) for one segment."""
    i = 0
    while i < len(words) and words[i] in _LEADING_KEYWORDS:
        i += 1
    if i < len(words) and words[i] == "env":
        i += 1
    assigns: dict[str, str] = {}
    while i < len(words):
        m = _ASSIGN_RE.match(words[i])
        if not m:
            break
        assigns[m.group(1)] = m.group(2)
        i += 1
    return assigns, words[i:]


def is_git_subcommand(words: list[str], sub: str) -> bool:
    """True when ``words`` run ``git [global options] <sub>``."""
    if not words or os.path.basename(words[0]) != "git":
        return False
    i = 1
    while i < len(words):
        w = words[i]
        if w in _GIT_OPTS_WITH_ARG:
            i += 2
            continue
        if w.startswith("-"):
            i += 1
            continue
        return w == sub
    return False


def gated_by_regex(pattern: re.Pattern[str]) -> Callable[[list[str]], bool]:
    """Gate predicate from a hook's own trigger regex, applied per segment."""
    return lambda words: bool(pattern.search(" ".join(words)))


def inline_bypass_check(
    command: str, env_name: str, gated: Callable[[list[str]], bool] | None = None
) -> tuple[bool, str]:
    """Return (bypassed, why_not) for an inline ``env_name=1`` prefix.

    ``gated`` picks the segments the hook would block (it gets the command words
    after the assignments); build it with ``gated_by_regex`` from the hook's own
    trigger. Every gated segment must carry the prefix, and at least one must
    exist. With no predicate, any prefixed segment counts. ``why_not`` is empty
    when the name is absent from the command, so callers can show it only when
    an agent tried the inline form.
    """
    if not isinstance(command, str) or env_name not in command:
        return False, ""
    segments = split_segments(command)
    if segments is None:
        return False, f"{env_name}=1 was ignored: the command could not be parsed (unbalanced quotes)."
    found = False
    for words in segments:
        assigns, rest = parse_segment(words)
        has_prefix = assigns.get(env_name) == "1" and bool(rest)
        if gated is None:
            if has_prefix:
                return True, ""
            continue
        if not gated(rest):
            continue
        if not has_prefix:
            return False, (
                f"{env_name}=1 was ignored: put it directly before each gated command "
                f"in the same segment (`{env_name}=1 <command>`), not in an export, echo or quoted text."
            )
        found = True
    if not found:
        return False, f"{env_name}=1 was ignored: it does not prefix a gated command."
    return True, ""


def inline_bypass(command: str, env_name: str, gated: Callable[[list[str]], bool] | None = None) -> bool:
    """True when every gated segment of ``command`` carries ``env_name=1`` inline."""
    return inline_bypass_check(command, env_name, gated)[0]


def grant_dir() -> Path:
    """Directory holding session grants; override with VEXJOY_BYPASS_GRANT_DIR (tests)."""
    override = os.environ.get("VEXJOY_BYPASS_GRANT_DIR")
    return Path(override) if override else Path.home() / ".claude" / "state" / "hook-bypass"


def valid_name(name: str) -> bool:
    return bool(_NAME_RE.match(name or ""))


def valid_session(session_id: object) -> bool:
    return isinstance(session_id, str) and bool(_SESSION_RE.match(session_id))


def grant_path(session_id: str, env_name: str) -> Path | None:
    if not (valid_session(session_id) and valid_name(env_name)):
        return None
    return grant_dir() / session_id / f"{env_name}.json"


def grant_expiry(session_id: str | None, env_name: str) -> float | None:
    """Return the grant's expiry (epoch seconds) when it is live, else None."""
    path = grant_path(session_id if isinstance(session_id, str) else "", env_name)
    if path is None:
        return None
    try:
        expires = float(json.loads(path.read_text(encoding="utf-8")).get("expires", 0))
    except (OSError, ValueError, TypeError, AttributeError):
        return None
    now = time.time()
    if now < expires <= now + GRANT_MAX_MINUTES * 60 + 5:
        return expires
    return None


def bypass_source(
    env_name: str,
    command: str | None = None,
    gated: Callable[[list[str]], bool] | None = None,
    session_id: str | None = None,
) -> str | None:
    """Return "env", "inline", "grant" or None for the bypass named ``env_name``.

    Pass the Bash ``command`` (with the hook's ``gated`` predicate) where the
    hook sees one, and the event's ``session_id`` always.
    """
    if os.environ.get(env_name) == "1":
        return "env"
    if command and inline_bypass(command, env_name, gated):
        return "inline"
    if isinstance(session_id, str) and session_id and grant_expiry(session_id, env_name) is not None:
        return "grant"
    return None


def bypass_hint(env_name: str, bash: bool) -> str:
    """One deny-message line naming the no-restart override (owner's call only)."""
    grant = f"`python3 ~/.claude/scripts/hook-bypass.py grant {env_name}`"
    if bash:
        return f"Owner-approved override, no restart: prefix the command with `{env_name}=1`, or run {grant}."
    return f"Owner-approved override, no restart: run {grant} (this session, 10 minutes)."
