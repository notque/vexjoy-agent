"""Shared git command parsing, Windows path normalization, and repo policy helpers."""

from __future__ import annotations

import json
import os
import re
import shlex
from collections.abc import Mapping
from pathlib import Path

# Git global options that may sit between `git` and the subcommand verb
# (e.g. `git -C dir commit`, `git -Cdir commit`, `git -c k=v commit`, `git --no-pager commit`).
GIT_OPTS_RE_STR = (
    r"\b(?i:git(?:\.exe)?)(?:\s+(?:-[Cc]\s*(?:\"[^\"]*\"|'[^']*'|[^\s\"']\S*)"
    r"|--(?:git-dir|work-tree|namespace|super-prefix|config-env)(?:=|\s+)(?:\"[^\"]*\"|'[^']*'|[^\s\"']\S*)"
    r"|--?[A-Za-z][\w-]*(?:=\S+)?))*\s+"
)
GIT_COMMIT_RE = re.compile(GIT_OPTS_RE_STR + r"commit(?:\s|$|[;&|)])", re.IGNORECASE)

_GIT_ENV_STRIP = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR")
_GIT_VALUE_OPTS = frozenset({"-c", "--git-dir", "--work-tree", "--namespace", "--super-prefix", "--config-env"})

_MSYS_DRIVE_RE = re.compile(r"^/([A-Za-z])(/.*)?$")


def clean_git_env(base_env: Mapping[str, str] | None = None) -> dict[str, str]:
    """Return a copy of *base_env* (or ``os.environ``) without git repo override variables."""
    env = dict(os.environ if base_env is None else base_env)
    for key in _GIT_ENV_STRIP:
        env.pop(key, None)
    return env


def normalize_bash_path(path: str) -> str:
    """Convert Git Bash / MSYS2 drive paths (`/c/Users/...`) to `C:/Users/...` on Windows."""
    if not path or os.name != "nt":
        return path
    m = _MSYS_DRIVE_RE.match(path)
    if m:
        drive = m.group(1).upper()
        rest = m.group(2) or "/"
        return f"{drive}:{rest}"
    return path


def _overlay_roots() -> list[Path]:
    """Return configured private overlay roots from ~/.claude/vexjoy/overlays.json."""
    cfg_path = Path.home() / ".claude" / "vexjoy" / "overlays.json"
    if not cfg_path.is_file():
        return []
    try:
        data = json.loads(cfg_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    roots: list[Path] = []
    for entry in data.get("overlays", []) if isinstance(data, dict) else []:
        if isinstance(entry, dict) and isinstance(entry.get("root"), str) and entry["root"]:
            try:
                roots.append(Path(os.path.expanduser(entry["root"])).resolve())
            except OSError:
                pass
    return roots


def is_private_or_runtime_skill_path(file_path: str) -> bool:
    """True when *file_path* targets a deployed runtime skills dir or a private overlay repo."""
    if not file_path:
        return False
    norm = normalize_bash_path(file_path).replace("\\", "/")
    lower = norm.lower()
    if any(
        seg in lower
        for seg in (
            "/.claude/skills/",
            "/.codex/skills/",
            "/.gemini/skills/",
            "/.gemini/config/skills/",
            "/private-skills/",
        )
    ):
        return True
    try:
        resolved = Path(os.path.expanduser(norm)).resolve()
    except OSError:
        return False
    for root in _overlay_roots():
        if resolved == root or root in resolved.parents:
            return True
    return False


def repo_allows_direct_main(repo_root: str | Path | None) -> bool:
    """True when *repo_root* explicitly opts in to direct commits on main/master.

    Opt-in sources:
      1. Marker file `<repo_root>/.vexjoy-allow-main-commits`
      2. Entry in `~/.claude/vexjoy/direct-main-repos.json` (`{"repos": [...]}`)
    """
    if not repo_root:
        return False
    try:
        root = Path(normalize_bash_path(str(repo_root))).resolve()
    except OSError:
        return False
    if (root / ".vexjoy-allow-main-commits").is_file():
        return True
    cfg_path = Path.home() / ".claude" / "vexjoy" / "direct-main-repos.json"
    if not cfg_path.is_file():
        return False
    try:
        data = json.loads(cfg_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    repos = data.get("repos", []) if isinstance(data, dict) else []
    for entry in repos:
        if not isinstance(entry, str) or not entry.strip():
            continue
        try:
            cand = Path(os.path.expanduser(normalize_bash_path(entry.strip()))).resolve()
        except OSError:
            continue
        if root == cand:
            return True
    return False


_WIN_PATH_RE = re.compile(r"[A-Za-z]:\\[^\s\"']*")


def split_shell_tokens(command: str, *, strict: bool = False) -> list[str]:
    """Tokenize a shell command with POSIX quoting while preserving Windows drive paths."""
    if not command:
        return []
    escaped = _WIN_PATH_RE.sub(lambda m: m.group(0).replace("\\", "\\\\"), command)
    try:
        return shlex.split(escaped, posix=True)
    except ValueError:
        if strict:
            raise
        return command.split()


def _split_shell_segments(command: str) -> list[str]:
    """Split *command* on unquoted shell separators (&&, ||, ;, |, &, newline) and subshell parens."""
    segments: list[str] = []
    buf: list[str] = []
    in_single = in_double = False
    subst_depth = 0
    i = 0
    while i < len(command):
        ch = command[i]
        if ch == "\\" and not in_single and i + 1 < len(command):
            buf.append(ch)
            buf.append(command[i + 1])
            i += 2
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
            buf.append(ch)
        elif ch == '"' and not in_single:
            in_double = not in_double
            buf.append(ch)
        elif not in_single and not in_double and ch == "(" and (i == 0 or command[i - 1] != "$"):
            seg = "".join(buf).strip()
            if seg:
                segments.append(seg)
            buf = []
            segments.append("(")
        elif not in_single and not in_double and ch == "(" and i > 0 and command[i - 1] == "$":
            subst_depth += 1
            buf.append(ch)
        elif not in_single and not in_double and ch == ")":
            if subst_depth > 0:
                subst_depth -= 1
                buf.append(ch)
            else:
                seg = "".join(buf).strip()
                if seg:
                    segments.append(seg)
                buf = []
                segments.append(")")
        elif not in_single and not in_double and ch in ";|&\n":
            seg = "".join(buf).strip()
            if seg:
                segments.append(seg)
            buf = []
            if i + 1 < len(command) and command[i + 1] == ch and ch in "|&":
                i += 1
        else:
            buf.append(ch)
        i += 1
    seg = "".join(buf).strip()
    if seg:
        segments.append(seg)
    return segments


def _resolve_dir(base: str | None, target: str) -> str | None:
    """Resolve *target* against *base*, preserving absolute/Windows drive paths."""
    if not target or "$" in target or "`" in target:
        return base
    expanded = normalize_bash_path(os.path.expanduser(target))
    if os.path.isabs(expanded) or re.match(r"^[A-Za-z]:[/\\]", expanded):
        return expanded
    if base:
        return os.path.normpath(os.path.join(base, expanded))
    return expanded


def extract_commit_cwds(command: str, default_cwd: str | None) -> list[str | None]:
    """Return the effective working directory for EVERY ``git commit`` segment in *command*.

    Walks chained shell segments with :func:`split_shell_tokens`, tracking
    relative/absolute ``cd`` (unquoted, single-quoted, or double-quoted),
    subshell ``(...)`` scoping, spaced ``git -C <dir>``, and fused ``git -C<dir>``.
    """
    current_cwd = normalize_bash_path(default_cwd) if default_cwd else default_cwd
    cwd_stack: list[str | None] = []
    cwds: list[str | None] = []

    for seg in _split_shell_segments(command):
        if seg == "(":
            cwd_stack.append(current_cwd)
            continue
        if seg == ")":
            if cwd_stack:
                current_cwd = cwd_stack.pop()
            continue

        toks = split_shell_tokens(seg)
        idx = 0
        while idx < len(toks) and "=" in toks[idx] and not toks[idx].startswith(("=", "-")):
            key = toks[idx].split("=", 1)[0]
            if key and key.replace("_", "").isalnum():
                idx += 1
                continue
            break
        toks = toks[idx:]
        if not toks:
            continue

        exe = toks[0].replace("\\", "/").rsplit("/", 1)[-1].lower().removesuffix(".exe")
        if exe == "cd":
            if len(toks) == 1:
                current_cwd = os.path.expanduser("~")
            else:
                arg_i = 1
                while arg_i < len(toks) and toks[arg_i].startswith("-") and toks[arg_i] != "-":
                    if toks[arg_i] == "--":
                        arg_i += 1
                        break
                    arg_i += 1
                if arg_i < len(toks) and toks[arg_i] != "-":
                    current_cwd = _resolve_dir(current_cwd, toks[arg_i])
            continue

        if exe == "git":
            git_cwd = current_cwd
            j = 1
            while j < len(toks):
                tok = toks[j]
                if tok == "--":
                    j += 1
                    break
                if tok == "-C" and j + 1 < len(toks):
                    git_cwd = _resolve_dir(git_cwd, toks[j + 1])
                    j += 2
                    continue
                if tok.startswith("-C") and len(tok) > 2:
                    git_cwd = _resolve_dir(git_cwd, tok[2:])
                    j += 1
                    continue
                if tok in _GIT_VALUE_OPTS and j + 1 < len(toks):
                    j += 2
                    continue
                if tok.startswith("-") and tok != "-":
                    j += 1
                    continue
                break
            if j < len(toks) and toks[j].lower() == "commit":
                cwds.append(git_cwd)

    return cwds
