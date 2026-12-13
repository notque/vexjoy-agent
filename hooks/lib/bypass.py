"""Shared hook bypass check: session env or an inline prefix on the command.

A hook bypass is a variable such as ``BRANCH_SAFETY_BYPASS=1``. It counts when:

| Source | Example | Scope |
|---|---|---|
| Session env | ``BRANCH_SAFETY_BYPASS=1 claude`` | Every call in the session |
| Inline prefix | ``BRANCH_SAFETY_BYPASS=1 git commit -m x`` | Only the shell segment it prefixes |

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

import os
import re
import shlex
from collections.abc import Callable

_ASSIGN_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)=(.*)$", re.DOTALL)
_SEPARATORS = {";", "&", "&&", "|", "||", "|&", "(", ")", "\n", ";;"}
_LEADING_KEYWORDS = {"then", "do", "else", "elif", "if", "while", "until", "!", "{", "time"}
_GIT_OPTS_WITH_ARG = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path"}


def split_segments(command: str) -> list[list[str]] | None:
    """Split a shell command into word lists, one per segment.

    Returns None when the command cannot be tokenized (fail closed).
    """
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


def inline_bypass(command: str, env_name: str, gated: Callable[[list[str]], bool] | None = None) -> bool:
    """True when every gated segment of ``command`` carries ``env_name=1`` inline.

    ``gated`` picks the segments the hook would block (it gets the command words
    after the assignments). With no predicate, any segment carrying the prefix
    counts. At least one gated segment must exist.
    """
    if not isinstance(command, str) or env_name not in command:
        return False
    segments = split_segments(command)
    if not segments:
        return False
    found = False
    for words in segments:
        assigns, rest = parse_segment(words)
        has_prefix = assigns.get(env_name) == "1" and bool(rest)
        if gated is None:
            if has_prefix:
                return True
            continue
        if not gated(rest):
            continue
        if not has_prefix:
            return False
        found = True
    return found


def bypass_source(
    env_name: str,
    command: str | None = None,
    gated: Callable[[list[str]], bool] | None = None,
) -> str | None:
    """Return "env", "inline" or None for the bypass named ``env_name``."""
    if os.environ.get(env_name) == "1":
        return "env"
    if command and inline_bypass(command, env_name, gated):
        return "inline"
    return None
