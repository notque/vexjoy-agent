#!/usr/bin/env python3
"""Fail when a tracked file carries a quoted chat prompt, a personal authority word, or a personal account.

This is an open-source toolkit. Repo files state rules plainly: they never
quote a person's chat prompts, never attribute a rule to a named or dated
speaker, and never frame a person as the authority over the agent.

Checks per line of every tracked text file (``git ls-files``):

1. The authority word (``o-w-n-e-r``, plural, possessive, any case, also
   inside identifiers such as ``x_<word>`` or ``<WORD>_X``), unless every
   hit sits inside an allowlisted technical span (GitHub slugs and API fields,
   CODEOWNERS, POSIX permission modes). Allowlisted spans are removed and
   the line is scanned again, so a bad use beside an allowed one still fails.
2. A dated attribution quote: ``YYYY-MM-DD: "..."`` or ``(YYYY-MM-DD, "...``.
3. A ``verbatim:`` or ``verbatim,`` lead-in followed by a quote or a date.
4. A hardcoded personal account or home path: the maintainer's GitHub login
   anywhere except the project's own repo slug (``<login>/vexjoy-agent``), and
   the maintainer's home dir (``/home/<login-on-the-dev-box>``). The user's
   own account is a per-install setting (``hooks/lib/gh_account.py``).

In the comments below, ``<W>`` stands for the scanned word.

Skipped: binary files and vendored upstream snapshots (directories with an
``UPSTREAM_REVISION`` file), which are checksummed copies of third-party text.

Usage:
    python3 scripts/check-prompt-leak.py [--repo PATH]

Exit codes: 0 clean, 1 findings. Prints ``path:line: reason`` only.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

# The word is assembled so this file does not match its own scan.
_W = "own" + "er"

# The authority word, standalone or as an identifier part; "ownership" does not match.
WORD_RE = re.compile(rf"(?<![A-Za-z]){_W}(?:'s|s)?(?![A-Za-z])", re.IGNORECASE)

# Allowlisted technical spans, one line each. Matched spans are blanked before the re-scan.
ALLOW_RES = [
    # GitHub slug parts: <W>/repo, <W>/REPO, {<W>}/{repo}, (host, <W>, repo), <W>: str, repo: str.
    re.compile(rf"\{{?{_W}\}}?\s*(?:/|,|:\s*str\s*,)\s*\{{?repo", re.IGNORECASE),
    # GitHub API and CLI fields: repo.<W>, <W>.login, ["<W>"]["login"], --<W>.
    re.compile(rf"repo(?:sitory)?\.{_W}|{_W}\.login|\[[\"']{_W}[\"']\]|--{_W}\b", re.IGNORECASE),
    # The CODEOWNERS file and its entries.
    re.compile(rf"\bcode{_W}s?\b|\bcode_{_W}s?\b", re.IGNORECASE),
    # GitHub author_association enum value <W>, listed beside MEMBER or COLLABORATOR.
    re.compile(rf"(?<=MEMBER)\W{{1,6}}{_W.upper()}(?=\W{{1,6}}(?:or\s+)?\W?COLLABORATOR)"),
    # Ansible file module: `<W>: root` (POSIX file ownership).
    re.compile(rf"^\s*{_W}:\s*root\s*$"),
    # OAuth 1.0 library keyword names (requests_oauthlib): resource_<W>_key, resource_<W>_secret.
    re.compile(rf"\bresource_{_W}_(?:key|secret)\b"),
    # POSIX permission modes: *_<W>_only* helpers, <W>-only next to an octal mode or "permissions"/"files".
    re.compile(rf"\w*_{_W}_only\w*", re.IGNORECASE),
    re.compile(rf"{_W}-only(?=\s*\((?:dirs\s+)?0?[0-7]{{3}}\b|\s+(?:permissions|files?)\b)", re.IGNORECASE),
    # POSIX file metadata: "file <W>", "<W> uid".
    re.compile(rf"\bfile {_W}\b|\b{_W} uid\b", re.IGNORECASE),
]

# Path-scoped allowlist: (path suffix, span regex).
PATH_ALLOW_RES = [
    # Claude Code plugin marketplace.json: the schema's required top-level "<W>" object.
    (".claude-plugin/marketplace.json", re.compile(rf"^\s*\"{_W}\"\s*:\s*\{{\s*$")),
    # Claude Code transcript record type "session-<W>", listed by the receipts drift probe.
    ("hooks/lib/receipts_lib.py", re.compile(rf"\"session-{_W}\"")),
]

# Personal identifiers, assembled so this file does not match its own scan.
_LOGIN = "not" + "que"
_HOME_USER = "feed" + "gen"
LOGIN_RE = re.compile(rf"(?<![A-Za-z0-9]){_LOGIN}(?![A-Za-z0-9])", re.IGNORECASE)
# The project's own repo slug: the one allowed use of the login.
PROJECT_SLUG_RE = re.compile(rf"(?<![A-Za-z0-9]){_LOGIN}/vexjoy-agent(?![\w-])", re.IGNORECASE)
HOME_PATH_RE = re.compile(rf"/home/{_HOME_USER}(?![A-Za-z0-9])")

DATED_QUOTE_RE = re.compile(r"20\d\d-\d\d-\d\d\)?\s*[:,]\s*[\"“]")
VERBATIM_RE = re.compile(r"\bverbatim\s*[:,]\s*(?:[\"“]|\(?20\d\d-)", re.IGNORECASE)

# Files skipped by path: binary-like assets the line scan cannot read.
SKIP_SUFFIXES = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".pdf", ".zip", ".gz", ".woff", ".woff2", ".mp4")


def vendored_dirs(files: list[str]) -> tuple[str, ...]:
    """Directories holding a checksummed upstream snapshot (marked by UPSTREAM_REVISION); never edited here."""
    return tuple(f.rsplit("/", 1)[0] + "/" for f in files if f.endswith("/UPSTREAM_REVISION"))


def scan_line(line: str, path: str = "") -> list[str]:
    """Return the reasons this line fails; empty when clean. ``path`` enables path-scoped allowlist entries."""
    reasons: list[str] = []
    if WORD_RE.search(line):
        stripped = line
        rxs = ALLOW_RES + [rx for suffix, rx in PATH_ALLOW_RES if path.endswith(suffix)]
        for rx in rxs:
            stripped = rx.sub(lambda m: " " * len(m.group(0)), stripped)
        if WORD_RE.search(stripped):
            reasons.append("personal authority word")
    if LOGIN_RE.search(PROJECT_SLUG_RE.sub(lambda m: " " * len(m.group(0)), line)):
        reasons.append("hardcoded personal GitHub account (use the configured account; see hooks/lib/gh_account.py)")
    if HOME_PATH_RE.search(line):
        reasons.append("hardcoded personal home path (use $HOME or a generic /home/user)")
    if DATED_QUOTE_RE.search(line):
        reasons.append("dated attribution quote")
    if VERBATIM_RE.search(line):
        reasons.append("verbatim quote lead-in")
    return reasons


def tracked_files(repo: Path) -> list[str]:
    """List tracked files under ``repo``."""
    out = subprocess.run(["git", "-C", str(repo), "ls-files", "-z"], capture_output=True, check=True)
    return [p for p in out.stdout.decode("utf-8", "replace").split("\0") if p]


def scan_repo(repo: Path) -> list[tuple[str, int, str]]:
    """Return ``(path, line_no, reason)`` for every finding in tracked text files."""
    findings: list[tuple[str, int, str]] = []
    files = tracked_files(repo)
    vendored = vendored_dirs(files)
    for rel in files:
        if rel.lower().endswith(SKIP_SUFFIXES) or rel.startswith(vendored):
            continue
        path = repo / rel
        if not path.is_file() or path.is_symlink():
            continue
        data = path.read_bytes()
        if b"\0" in data[:8192]:
            continue
        for n, line in enumerate(data.decode("utf-8", "replace").splitlines(), 1):
            for reason in scan_line(line, rel):
                findings.append((rel, n, reason))
    return findings


def main(argv: list[str] | None = None) -> int:
    """Entry point."""
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--repo", type=Path, default=Path(__file__).resolve().parents[1])
    args = ap.parse_args(argv)
    findings = scan_repo(args.repo.resolve())
    for rel, n, reason in findings:
        print(f"{rel}:{n}: {reason}")
    print(f"check-prompt-leak: {len(findings)} finding(s)", file=sys.stderr)
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
