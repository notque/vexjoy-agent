#!/usr/bin/env python3
"""Triage branches that never reached the default branch: delete merged and worthless ones, keep real work.

Owner, 2026-12-07: "if there is work that never reached main, we need decisions to check it out and see
if it adds any value or delete." Then: "well, we need to real unshipped work."

Stages:
  1. Gather (code only). Every local and origin branch except the default branch gets a class:
     PROTECTED  never touched: default branch, checked out in a worktree, open PR, commit in the last
                ``--recent-days`` days, or a name matching backup*/keep*. Protection is by name, so a
                reason on the local or the origin side protects both.
     MERGED     the tip is an ancestor of origin/<default>, equals the head of a merged PR, or merging
                it into origin/<default> changes nothing (``git merge-tree --write-tree``).
     UNMERGED   everything else, with an evidence bundle: commits ahead, age, author dates, diff stat,
                per-file status against main, and a capped diff of only what main still lacks.
  2. Judge (decisions, Gemini first). Each unmerged tip gets a Choice asked in both option orders:
     superseded / no_value / salvage / unsure. A screen pass sends compact bundles in batches; tips
     the screen does not settle as a delete get a detail pass with the full capped diff and two Nouls.
     An answer counts only when both orders agree with top probability >= 0.6; else it is unsure.
     A tip over the run budget, or with a failed or invalid answer, stays unjudged and is kept.
  3. Act. Default is a dry run. ``--apply`` writes a git bundle of every branch it will delete to
     ``~/cold/<repo>/branch-backups/<timestamp>.bundle`` (chmod 600, ``git bundle verify``, and every
     ref checked with ``git bundle list-heads``), writes the report next to it, then deletes MERGED,
     superseded, and no_value branches: local with ``git branch -D``, origin with a leased
     ``git push --delete`` in batches. PROTECTED, salvage, unsure, and unjudged branches stay.

The script runs ``git branch -D`` itself, which the dangerous-command hook blocks as a Bash command.
The owner authorized deleting merged and no-value branches for this cleanup; the backup bundle is
mandatory for that reason, and the report carries a restore command for every deleted branch.

A repo whose AGENTS.md forbids git commands in its tree (a production checkout) is refused before
any git call: run the triage in that project's dev clone instead.

Usage:
  python3 scripts/branch-triage.py --repo PATH                    # dry run, judged
  python3 scripts/branch-triage.py --repo PATH --no-judge         # dry run, gather only, no tokens
  python3 scripts/branch-triage.py --repo PATH --apply --reuse-report REPORT.json
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import os
import re
import subprocess
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
REMOTE = "origin"
PROTECTED_PATTERNS = ("backup*", "keep*")
RECENT_DAYS = 3
TOP_P_MIN = 0.6
SCREEN_VALUE_MAX = 0.5  # a screen delete stands only when the value Noul is below this
VALUE_VETO = 0.7  # detail Noul "main lacks wanted work" above this turns a delete into unsure
DELETE_ANSWERS = ("superseded", "no_value")
OPTIONS = ("superseded", "no_value", "salvage", "unsure")
TARGET_REQUEST_TOKENS = 3_500
DEFAULT_RUN_TOKENS = 50_000
SCREEN_DIFF_CHARS = 800
SCREEN_FILES_CAP = 12
DETAIL_DIFF_CHARS = 12_000  # ~3k tokens; shrunk until one request fits the target
SUBJECTS_CAP = 12
FILES_CAP = 30
PUSH_BATCH = 50
SENSITIVE_NAMES = (".env", ".env.*", "*.pem", "*.key", "id_*", "token.json", ".tokens", "*.p12", "*.pfx")

# Phrases in a target repo's AGENTS.md that forbid git in that tree (mmr-ratings: "Run no git command in this tree").
NO_GIT_RE = re.compile(
    r"\b(run no git commands?|no git commands?\b[^.\n]{0,40}\b(here|in this tree)|"
    r"(never|do not|don't) run (any )?git\b[^.\n]{0,40}\b(here|in this (tree|checkout|directory)))",
    re.IGNORECASE,
)

CRITERIA = {
    "superseded": {
        "what": "The branch's intent is already on main in another form, or the files it changes are gone from main.",
        "not_for": "Changes main still lacks.",
    },
    "no_value": {
        "what": "Scratch, an abandoned experiment, a review, rebase, retrigger, or temp copy, or a change "
        "a maintainer would not want today.",
        "not_for": "A working feature, fix, or doc that main lacks.",
    },
    "salvage": {
        "what": "Adds a real feature, fix, test, or doc that main lacks and a maintainer would want revived as a PR.",
        "not_for": "Work already on main, or throwaway work.",
    },
    "unsure": {"what": "The evidence does not settle it.", "not_for": "Cases the evidence settles."},
}


class TriageError(RuntimeError):
    pass


# ---------------------------------------------------------------------------
# git plumbing
# ---------------------------------------------------------------------------


class Git:
    def __init__(self, repo: Path):
        self.repo = repo
        self.calls: list[list[str]] = []

    def run(self, *args: str, check: bool = True, timeout: float = 300) -> subprocess.CompletedProcess:
        cmd = ["git", "-C", str(self.repo), *args]
        self.calls.append(list(args))
        env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"}
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=env)
        if check and proc.returncode != 0:
            raise TriageError(f"git {' '.join(args)} failed: {proc.stderr.strip()[:300]}")
        return proc

    def out(self, *args: str) -> str:
        return self.run(*args).stdout.strip()

    def ok(self, *args: str) -> bool:
        return self.run(*args, check=False).returncode == 0


def git_forbidden(repo: Path) -> str | None:
    """Return the AGENTS.md path when the target tree forbids git commands; read only, no git."""
    for name in ("AGENTS.md", "CLAUDE.md"):
        path = repo / name
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if NO_GIT_RE.search(text):
            return str(path)
    return None


def repo_name(git: Git) -> str:
    common = Path(git.out("rev-parse", "--path-format=absolute", "--git-common-dir"))
    if common.name == ".git":
        return common.parent.name
    return common.name.removesuffix(".git")


def default_branch(git: Git) -> str:
    proc = git.run("symbolic-ref", "--short", f"refs/remotes/{REMOTE}/HEAD", check=False)
    if proc.returncode == 0 and proc.stdout.strip():
        return proc.stdout.strip().split("/", 1)[1]
    proc = git.run("ls-remote", "--symref", REMOTE, "HEAD", check=False)
    m = re.search(r"ref: refs/heads/(\S+)\s+HEAD", proc.stdout)
    if m:
        return m.group(1)
    for cand in ("main", "master"):
        if git.ok("rev-parse", "--verify", "--quiet", f"refs/remotes/{REMOTE}/{cand}"):
            return cand
    raise TriageError("cannot find the default branch")


def local_heads(git: Git) -> dict[str, str]:
    raw = git.out("for-each-ref", "--format=%(refname:strip=2)%00%(objectname)", "refs/heads")
    return dict(line.split("\0", 1) for line in raw.splitlines() if line)


def remote_heads(git: Git) -> dict[str, str] | None:
    proc = git.run("ls-remote", "--heads", REMOTE, check=False, timeout=120)
    if proc.returncode != 0:
        return None
    heads = {}
    for line in proc.stdout.splitlines():
        sha, _, ref = line.partition("\t")
        if ref.startswith("refs/heads/"):
            heads[ref.removeprefix("refs/heads/")] = sha
    return heads


def tracking_heads(git: Git) -> dict[str, str]:
    raw = git.out("for-each-ref", "--format=%(refname)%00%(objectname)%00%(symref)", f"refs/remotes/{REMOTE}")
    heads = {}
    for line in raw.splitlines():
        ref, sha, symref = line.split("\0")
        if symref:
            continue
        heads[ref.removeprefix(f"refs/remotes/{REMOTE}/")] = sha
    return heads


def worktree_branches(git: Git) -> set[str]:
    out = git.out("worktree", "list", "--porcelain")
    return {
        line.split(" ", 1)[1].removeprefix("refs/heads/") for line in out.splitlines() if line.startswith("branch ")
    }


def commit_time(git: Git, sha: str) -> int | None:
    proc = git.run("show", "-s", "--format=%ct", sha, check=False)
    return int(proc.stdout.strip()) if proc.returncode == 0 and proc.stdout.strip() else None


def gh_prs(repo: Path) -> list[dict] | None:
    """Every PR (any state) with its head; None when gh does not work for this repo."""
    try:
        proc = subprocess.run(
            [
                "gh",
                "pr",
                "list",
                "--state",
                "all",
                "--limit",
                "10000",
                "--json",
                "number,state,headRefName,headRefOid,title",
            ],
            cwd=repo,
            capture_output=True,
            text=True,
            timeout=300,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0:
        return None
    try:
        return json.loads(proc.stdout or "[]")
    except json.JSONDecodeError:
        return None


# ---------------------------------------------------------------------------
# gather
# ---------------------------------------------------------------------------


@dataclass
class Target:
    """One ref that may be deleted: a local branch or an origin branch."""

    name: str
    side: str  # "local" or "remote"
    sha: str
    cls: str = ""  # PROTECTED / MERGED / UNMERGED
    reasons: list[str] = field(default_factory=list)
    verdict: str = ""  # delete / keep
    judgment: str = ""  # superseded / no_value / salvage / unsure / unjudged

    @property
    def ref(self) -> str:
        return f"refs/heads/{self.name}" if self.side == "local" else f"refs/remotes/{REMOTE}/{self.name}"

    @property
    def label(self) -> str:
        return self.name if self.side == "local" else f"{REMOTE}/{self.name}"


def is_sensitive(path: str) -> bool:
    base = path.rsplit("/", 1)[-1]
    return any(fnmatch.fnmatch(base, pat) for pat in SENSITIVE_NAMES)


def redact(text: str) -> str:
    try:
        sys.path.insert(0, str(SCRIPTS_DIR))
        import jev_redact

        return jev_redact.redact_text(text)[0]
    except Exception:  # redaction module missing: drop long opaque tokens as a floor
        return re.sub(r"[A-Za-z0-9_\-+/=]{32,}", "<redacted:token>", text)


def truncate(text: str, cap: int) -> str:
    """Keep head and tail; say how much was cut."""
    if len(text) <= cap:
        return text
    keep = cap - 80
    head, tail = text[: keep * 2 // 3], text[-(keep // 3) :]
    return f"{head}\n[... {len(text) - len(head) - len(tail)} chars omitted ...]\n{tail}"


def strip_sensitive_hunks(diff: str) -> str:
    out, skip = [], False
    for line in diff.splitlines():
        if line.startswith("diff --git "):
            path = line.split(" b/", 1)[-1]
            skip = is_sensitive(path)
            if skip:
                out.append(f"{line}\n[diff omitted: sensitive file]")
                continue
        if not skip:
            out.append(line)
    return "\n".join(out)


def tree_blobs(git: Git, rev: str) -> dict[str, str]:
    """path -> blob for every file in ``rev``; cached per run (one call, not one per file)."""
    cache = git.__dict__.setdefault("_tree_cache", {})
    if rev not in cache:
        raw = git.run("ls-tree", "-r", "-z", "--full-tree", rev).stdout
        blobs = {}
        for rec in raw.split("\0"):
            if not rec:
                continue
            meta, _, path = rec.partition("\t")
            blobs[path] = meta.split()[2]
        cache[rev] = blobs
    return cache[rev]


def raw_changes(git: Git, mb: str, sha: str) -> list[tuple[str, str, list[str]]]:
    """(status letter, branch blob, paths) per changed file, from one ``git diff --raw``."""
    fields = git.run("diff", "--raw", "--no-abbrev", "-z", "-M", mb, sha).stdout.split("\0")
    out, i = [], 0
    while i < len(fields) and fields[i].startswith(":"):
        meta = fields[i][1:].split()
        code = meta[4][0]
        n = 2 if code in "RC" else 1
        out.append((code, meta[3], fields[i + 1 : i + 1 + n]))
        i += 1 + n
    return out


def main_commit_keys(git: Git, base: str) -> dict[tuple[str, str], str]:
    """(author time, subject) -> SHA for every commit on the default branch; cached per run."""
    cache = git.__dict__.setdefault("_main_keys", {})
    if base not in cache:
        raw = git.out("log", "--format=%H%x00%at%x00%s", base)
        keys: dict[tuple[str, str], str] = {}
        for line in raw.splitlines():
            if line.count("\0") == 2:
                h, at, subj = line.split("\0", 2)
                keys.setdefault((at, subj), h)
        cache[base] = keys
    return cache[base]


def patch_ids(git: Git, shas: list[str]) -> dict[str, str]:
    """SHA -> ``git patch-id --stable`` (empty for merges and empty commits); two git calls per batch, cached."""
    cache = git.__dict__.setdefault("_patch_ids", {})
    todo = sorted({s for s in shas if s not in cache})
    if todo:
        env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"}
        log = subprocess.run(
            [
                "git",
                "-C",
                str(git.repo),
                "log",
                "--no-walk=unsorted",
                "--stdin",
                "-p",
                "--no-merges",
                "--no-color",
                "--no-ext-diff",
                "--format=commit %H",
            ],
            input="\n".join(todo).encode(),
            capture_output=True,
            timeout=1800,
            env=env,
        )
        pid = subprocess.run(
            ["git", "-C", str(git.repo), "patch-id", "--stable"],
            input=log.stdout,
            capture_output=True,
            timeout=1800,
            env=env,
        )
        if log.returncode != 0 or pid.returncode != 0:
            raise TriageError("git patch-id failed")
        for line in pid.stdout.decode(errors="replace").splitlines():
            parts = line.split()
            if len(parts) == 2:
                cache[parts[1]] = parts[0]
        for sha in todo:
            cache.setdefault(sha, "")
    return {sha: cache[sha] for sha in shas}


def commits_ahead(git: Git, base: str, sha: str) -> tuple[list[list[str]], list[list[str]]]:
    """(all commits in base..sha, the ones with no twin on main). Rows: sha, author time, date, subject.

    A twin has the same author time and subject, so it survives a history rewrite (filter-repo, scrub,
    rebase) that gives the same change a new SHA. ``git commit --amend`` keeps both, so a non-merge
    twin must also have the same ``git patch-id --stable``; a twin whose patch differs is unique.
    """
    raw = git.out("log", "--format=%H%x00%at%x00%as%x00%P%x00%s", f"{base}..{sha}")
    rows, merges = [], set()
    for line in raw.splitlines():
        if line.count("\0") != 4:
            continue
        h, at, day, parents, subj = line.split("\0", 4)
        if len(parents.split()) > 1:
            merges.add(h)
        rows.append([h, at, day, subj])
    keys = main_commit_keys(git, base)
    twins = {r[0]: keys[(r[1], r[3])] for r in rows if (r[1], r[3]) in keys and r[0] not in merges}
    pids = patch_ids(git, [*twins, *twins.values()]) if twins else {}
    unique = []
    for r in rows:
        if (r[1], r[3]) not in keys or (r[0] in twins and pids[r[0]] != pids[twins[r[0]]]):
            unique.append(r)
    return rows, unique


def classify_merged(git: Git, sha: str, base: str, base_tree: str, merged_heads: dict[str, int]) -> str | None:
    if git.ok("merge-base", "--is-ancestor", sha, base):
        return "tip is an ancestor of the default branch"
    if sha in merged_heads:
        return f"tip is the head of merged PR #{merged_heads[sha]}"
    rows, unique = commits_ahead(git, base, sha)
    if rows and not unique:
        return "every commit ahead is on main under a new SHA (same author time, subject, and patch; rewritten history)"
    proc = git.run("merge-tree", "--write-tree", base, sha, check=False)
    if proc.returncode == 0 and proc.stdout.split("\n", 1)[0].strip() == base_tree:
        return "merging it into the default branch changes nothing"
    return None


def evidence(git: Git, sha: str, base: str, now: float) -> dict[str, Any]:
    """Bounded evidence for one unmerged tip; diffs hold only what main still lacks."""
    ev: dict[str, Any] = {}
    mb_proc = git.run("merge-base", base, sha, check=False)
    mb = mb_proc.stdout.strip() if mb_proc.returncode == 0 else ""
    rows, unique = commits_ahead(git, base, sha)
    ev["commits_ahead"] = len(unique)
    ev["subjects"] = [redact(r[3]) for r in unique[:SUBJECTS_CAP]]
    if len(unique) > SUBJECTS_CAP:
        ev["subjects_omitted"] = len(unique) - SUBJECTS_CAP
    dates = [r[2] for r in unique]
    if dates:
        ev["author_dates"] = f"{min(dates)} to {max(dates)}"
    tip_ts = commit_time(git, sha) or now
    ev["age_days"] = int((now - tip_ts) // 86400)
    if len(unique) < len(rows) or not mb:
        ev["note"] = (
            f"branch carries old (pre-rewrite) history: {len(rows) - len(unique)} of {len(rows)} commits "
            "ahead are already on main under new SHAs; evidence covers only the rest"
        )
        return _rewritten_evidence(git, ev, base, sha, unique)
    ev["diff_stat"] = git.out("diff", "--shortstat", mb, sha)
    files = []
    pending = []
    main_blobs = tree_blobs(git, base)
    for code, branch_blob, paths in raw_changes(git, mb, sha):
        path = paths[-1]
        entry: dict[str, str] = {"path": path}
        if code == "A":
            entry["status"] = "added"
        elif code == "D":
            entry["status"] = "deleted"
        elif code == "R":
            entry["status"] = f"renamed from {paths[0]}"
        else:
            entry["status"] = "modified"
        main_blob = main_blobs.get(path)
        if code == "D":
            entry["on_main"] = "deletion already on main" if main_blob is None else "file still on main"
        elif main_blob is None:
            entry["on_main"] = "file gone from main" if code != "A" else "not on main"
        elif main_blob == branch_blob:
            entry["on_main"] = "already identical on main"
        else:
            entry["on_main"] = "differs from main"
        if entry["on_main"] not in ("already identical on main", "deletion already on main"):
            pending.append(path)
        files.append(entry)
    ev["files_total"] = len(files)
    ev["files_already_on_main"] = len(files) - len(pending)
    ev["files"] = files[:FILES_CAP]
    mt = git.run("merge-tree", "--write-tree", base, sha, check=False)
    if mt.returncode == 0:
        tree = mt.stdout.split("\n", 1)[0].strip()
        diff = git.out("diff", base, tree)  # exactly what merging the branch would add to main
    else:
        ev["conflicts_with_main"] = True
        diff = git.out("diff", mb, sha, "--", *pending) if pending else ""
    ev["diff_chars"] = len(diff)
    ev["_diff"] = redact(truncate(strip_sensitive_hunks(diff), DETAIL_DIFF_CHARS * 2))
    return ev


def _rewritten_evidence(git: Git, ev: dict[str, Any], base: str, sha: str, unique: list[list[str]]) -> dict[str, Any]:
    """Evidence from only the commits with no twin on main: their files, and their own patches."""
    shas = [r[0] for r in unique[:50]]
    paths: list[str] = []
    for c in shas:
        out = git.run("diff-tree", "--no-commit-id", "-r", "--name-only", "-z", "-m", "--first-parent", c).stdout
        for p in out.split("\0"):
            if p and p not in paths:
                paths.append(p)
    tip_blobs, main_blobs = tree_blobs(git, sha), tree_blobs(git, base)
    files, pending = [], []
    for path in paths:
        tb, mbb = tip_blobs.get(path), main_blobs.get(path)
        entry = {"path": path, "status": "deleted" if tb is None else "changed"}
        if tb is None:
            entry["on_main"] = "deletion already on main" if mbb is None else "file still on main"
        elif mbb is None:
            entry["on_main"] = "not on main"
        elif tb == mbb:
            entry["on_main"] = "already identical on main"
        else:
            entry["on_main"] = "differs from main"
        if entry["on_main"] not in ("already identical on main", "deletion already on main"):
            pending.append(path)
        files.append(entry)
    ev["diff_stat"] = f"{len(paths)} files touched by the {len(unique)} commits not on main"
    ev["files_total"] = len(files)
    ev["files_already_on_main"] = len(files) - len(pending)
    ev["files"] = files[:FILES_CAP]
    diff = ""
    if shas and pending:
        diff = git.out("show", "--format=commit %h %s", "-m", "--first-parent", *shas, "--", *pending[:200])
    ev["diff_chars"] = len(diff)
    ev["_diff"] = redact(truncate(strip_sensitive_hunks(diff), DETAIL_DIFF_CHARS * 2))
    return ev


def main_summary(git: Git, base: str, default: str) -> dict[str, Any]:
    readme = ""
    for name in ("README.md", "README.rst", "README"):
        proc = git.run("show", f"{base}:{name}", check=False)
        if proc.returncode == 0:
            readme = "\n".join(proc.stdout.splitlines()[:10])[:600]
            break
    tops = git.out("ls-tree", "--name-only", base).split()
    recent = git.out("log", "--format=%s", "-n", "10", base).splitlines()
    return {
        "default_branch": default,
        "readme_head": redact(readme),
        "top_level": tops[:40],
        "recent_main_commits": [redact(s)[:120] for s in recent],
    }


def gather(git: Git, *, recent_days: int, now: float, use_gh: bool = True) -> dict[str, Any]:
    git.run("fetch", "--quiet", REMOTE, timeout=600)  # no prune: other sessions may rely on tracking refs
    default = default_branch(git)
    base = f"refs/remotes/{REMOTE}/{default}"
    base_tree = git.out("rev-parse", f"{base}^{{tree}}")
    locals_ = local_heads(git)
    remotes = remote_heads(git)
    remote_ok = remotes is not None
    tracking = tracking_heads(git)
    if remotes is None:
        remotes = {}
    prs = gh_prs(git.repo) if use_gh else None
    open_pr = {p["headRefName"]: p["number"] for p in prs or [] if p.get("state") == "OPEN"}
    merged_heads = {p["headRefOid"]: p["number"] for p in prs or [] if p.get("state") == "MERGED"}
    closed_pr = {p["headRefName"]: p["number"] for p in prs or [] if p.get("state") == "CLOSED"}
    in_worktree = worktree_branches(git)

    targets: list[Target] = []
    for name, sha in sorted(locals_.items()):
        targets.append(Target(name, "local", sha))
    for name, sha in sorted(remotes.items()):
        if tracking.get(name) != sha:
            # The tracking ref is stale even after the fetch: do not touch what we cannot back up.
            targets.append(Target(name, "remote", sha, cls="PROTECTED", reasons=["tracking ref out of date"]))
            continue
        targets.append(Target(name, "remote", sha))

    protect: dict[str, list[str]] = {}

    def add(name: str, why: str) -> None:
        protect.setdefault(name, [])
        if why not in protect[name]:
            protect[name].append(why)

    cutoff = now - recent_days * 86400
    for t in targets:
        if t.name == default:
            add(t.name, "default branch")
        if t.name in in_worktree:
            add(t.name, "checked out in a worktree")
        if t.name in open_pr:
            add(t.name, f"open PR #{open_pr[t.name]}")
        if any(fnmatch.fnmatch(t.name.lower(), p) for p in PROTECTED_PATTERNS):
            add(t.name, "backup/keep name")
        ts = commit_time(git, t.sha)
        if ts is None or ts >= cutoff:
            add(t.name, f"commit in the last {recent_days} days" if ts else "tip commit not available")
        if t.side == "remote" and prs is None:
            add(t.name, "gh unavailable: open PRs unknown")
        if t.side == "remote" and not remote_ok:
            add(t.name, "origin unreachable")

    merged_cache: dict[str, str | None] = {}
    for t in targets:
        if t.cls == "PROTECTED" or t.name in protect:
            t.cls = "PROTECTED"
            t.reasons = t.reasons + protect.get(t.name, [])
            continue
        if t.sha not in merged_cache:
            merged_cache[t.sha] = classify_merged(git, t.sha, base, base_tree, merged_heads)
        why = merged_cache[t.sha]
        if why:
            t.cls, t.reasons = "MERGED", [why]
        else:
            t.cls = "UNMERGED"
            if t.name in closed_pr:
                t.reasons.append(f"PR #{closed_pr[t.name]} closed without merge")

    tips: dict[str, dict[str, Any]] = {}
    for t in targets:
        if t.cls != "UNMERGED" or t.sha in tips:
            continue
        ev = evidence(git, t.sha, base, now)
        tips[t.sha] = ev
    for t in targets:
        if t.cls == "UNMERGED":
            tips[t.sha].setdefault("names", [])
            if t.label not in tips[t.sha]["names"]:
                tips[t.sha]["names"].append(t.label)
            for r in t.reasons:
                tips[t.sha].setdefault("pr_history", [])
                if r not in tips[t.sha]["pr_history"]:
                    tips[t.sha]["pr_history"].append(r)

    return {
        "default": default,
        "base": base,
        "gh_available": prs is not None,
        "origin_reachable": remote_ok,
        "targets": targets,
        "tips": tips,
        "main": main_summary(git, base, default),
    }


# ---------------------------------------------------------------------------
# judge
# ---------------------------------------------------------------------------


def estimate_tokens(value: Any) -> int:
    try:
        sys.path.insert(0, str(SCRIPTS_DIR))
        import jev_limits

        return jev_limits.estimate_tokens(value)
    except Exception:
        return len(json.dumps(value)) // 4 + 1


def bundle_for(ev: dict[str, Any], diff_chars: int, files_cap: int = FILES_CAP) -> dict[str, Any]:
    b = {k: v for k, v in ev.items() if not k.startswith("_")}
    b["files"] = ev.get("files", [])[:files_cap]
    if ev.get("_diff"):
        b["diff_not_on_main"] = truncate(ev["_diff"], diff_chars)
    return b


def choice_q(key: str, reverse: bool) -> dict[str, Any]:
    order = list(reversed(OPTIONS)) if reverse else list(OPTIONS)
    return {
        "type": "choice",
        "instructions": f"Branch `branches.{key}` never reached main (`main` describes main now). "
        "What should happen to it?",
        "criteria": {o: CRITERIA[o] for o in order},
    }


def noul_qs(key: str) -> dict[str, Any]:
    return {
        f"{key}__value": {
            "type": "noul",
            "instructions": f"Does `branches.{key}` add a working change that main still lacks and a maintainer would want?",
        },
        f"{key}__scratch": {
            "type": "noul",
            "instructions": f"Is `branches.{key}` a scratch, review, rebase, retrigger, or temporary copy branch?",
        },
    }


def read_choice(ans: dict[str, Any] | None) -> tuple[str | None, float, dict[str, float]]:
    if not isinstance(ans, dict) or not isinstance(ans.get("choice"), str):
        return None, 0.0, {}
    probs = ans.get("probabilities") or {}
    top = max(probs.values()) if probs else 0.0
    return ans["choice"], float(top), {k: round(float(v), 3) for k, v in probs.items()}


def combine(fwd: dict | None, rev: dict | None) -> tuple[str, dict[str, Any]]:
    c1, p1, pr1 = read_choice(fwd)
    c2, p2, pr2 = read_choice(rev)
    rec = {"forward": {"choice": c1, "probabilities": pr1}, "reversed": {"choice": c2, "probabilities": pr2}}
    if c1 is None or c2 is None:
        return "unjudged", rec
    if c1 == c2 and min(p1, p2) >= TOP_P_MIN:
        return c1, rec
    return "unsure", rec


class Judge:
    def __init__(self, main: dict[str, Any], *, max_run_tokens: int, timeout: float, evaluate=None):
        self.main = main
        self.max_run_tokens = max_run_tokens
        self.timeout = timeout
        self._evaluate = evaluate
        self.spent_est = 0
        self.spent_reported = 0
        self.requests: list[dict[str, Any]] = []

    def evaluate(self, state, questions):
        if self._evaluate is None:
            sys.path.insert(0, str(SCRIPTS_DIR))
            import jev_transport

            self._evaluate = lambda s, q: jev_transport.evaluate_packed(s, q, timeout=self.timeout)
        return self._evaluate(state, questions)

    def _send(self, state, questions, stage: str) -> dict[str, Any] | None:
        est = estimate_tokens({"state": state, "questions": questions})
        # Budget on billed tokens: scale the estimate by the billed/estimated ratio seen so far
        # (Gemini bills about 1.35x the local estimate on this workload).
        answered_est = sum(r["est_tokens"] for r in self.requests if r.get("input_tokens"))
        ratio = max(1.0, self.spent_reported / answered_est) if answered_est else 1.4
        spent = max(self.spent_reported, int(self.spent_est * ratio))
        if spent + int(est * ratio) > self.max_run_tokens:
            return None
        self.spent_est += est
        rec: dict[str, Any] = {"stage": stage, "est_tokens": est, "keys": sorted({k.split("__")[0] for k in questions})}
        try:
            data = self.evaluate(state, questions)
        except Exception as exc:  # any transport failure leaves these tips unjudged (kept)
            rec["error"] = f"{type(exc).__name__}: {str(exc)[:200]}"
            self.requests.append(rec)
            return {}
        meta = data.get("_meta") or {}
        usage = data.get("usage") or {}
        rec["provider"] = meta.get("provider", "jev")
        if meta.get("fallback_from"):
            rec["fallback_from"] = meta["fallback_from"]
        rec["input_tokens"] = usage.get("input_tokens")
        self.spent_reported += int(usage.get("input_tokens") or 0)
        try:
            import jev_router_common

            valid, problems = jev_router_common.validate_jev_response(data)
        except Exception:
            valid, problems = isinstance(data.get("answers"), dict), []
        if not valid:
            rec["error"] = f"invalid response: {problems[:3]}"
            self.requests.append(rec)
            return {}
        self.requests.append(rec)
        return {"answers": data["answers"], "provider": rec["provider"]}

    def run(self, tips: dict[str, dict[str, Any]], prior: dict[str, dict] | None = None) -> dict[str, dict]:
        """Return sha -> judgment record. Screen in batches, then detail one tip per request."""
        results: dict[str, dict] = {}
        keys = {}
        twin_of: dict[str, str] = {}  # sha -> sha judged for identical evidence (local vs origin copies)
        seen: dict[str, str] = {}
        for i, sha in enumerate(tips):
            if (
                prior
                and sha in prior
                and prior[sha].get("judgment") not in (None, "unjudged")
                and not prior[sha].get("incomplete")
            ):
                results[sha] = {**prior[sha], "reused": True}
                continue
            ev = tips[sha]
            fp = json.dumps([ev.get("subjects"), [f["path"] for f in ev.get("files", [])], ev.get("_diff", "")[:4000]])
            if fp in seen:
                twin_of[sha] = seen[fp]
                continue
            seen[fp] = sha
            keys[f"b{i}"] = sha
        # screen
        batch_state: dict[str, Any] = {}
        batch_q: dict[str, Any] = {}

        def flush() -> None:
            if not batch_q:
                return
            resp = self._send({"main": self.main, "branches": dict(batch_state)}, dict(batch_q), "screen")
            for key in batch_state:
                sha = keys[key]
                if resp is None:
                    results[sha] = {"judgment": "unjudged", "why": "over run budget"}
                    continue
                answers = resp.get("answers") or {}
                verdict, rec = combine(answers.get(f"{key}__fwd"), answers.get(f"{key}__rev"))
                value = (answers.get(f"{key}__value") or {}).get("noul")
                rec["nouls"] = {"main_lacks_wanted_work": value}
                if verdict in DELETE_ANSWERS and not (isinstance(value, (int, float)) and value < SCREEN_VALUE_MAX):
                    verdict = "unsure"  # a screen delete needs the value Noul to agree; the detail pass decides
                    rec["veto"] = f"value Noul {value} not below {SCREEN_VALUE_MAX}"
                results[sha] = {"judgment": verdict, "screen": rec, "provider": resp.get("provider")}
            batch_state.clear()
            batch_q.clear()

        for key, sha in keys.items():
            bundle = bundle_for(tips[sha], SCREEN_DIFF_CHARS, SCREEN_FILES_CAP)
            qs = {
                f"{key}__fwd": choice_q(key, False),
                f"{key}__rev": choice_q(key, True),
                f"{key}__value": noul_qs(key)[f"{key}__value"],
            }
            trial = {"main": self.main, "branches": {**batch_state, key: bundle}}
            if batch_q and estimate_tokens({"state": trial, "questions": {**batch_q, **qs}}) > TARGET_REQUEST_TOKENS:
                flush()
            batch_state[key] = bundle
            batch_q.update(qs)
        flush()

        # detail: everything the screen did not settle as a delete
        for key, sha in keys.items():
            res = results.get(sha, {})
            if res.get("judgment") in DELETE_ANSWERS or res.get("why") == "over run budget":
                continue
            qs = {f"{key}__fwd": choice_q(key, False), f"{key}__rev": choice_q(key, True), **noul_qs(key)}
            chars = DETAIL_DIFF_CHARS
            while True:
                state = {"main": self.main, "branches": {key: bundle_for(tips[sha], chars)}}
                if estimate_tokens({"state": state, "questions": qs}) <= TARGET_REQUEST_TOKENS or chars < 400:
                    break
                chars = int(chars * 0.75)
            resp = self._send(state, qs, "detail")
            if resp is None:
                res.setdefault("detail", "skipped: over run budget")
                res["incomplete"] = True
                results[sha] = res
                continue
            answers = resp.get("answers") or {}
            verdict, rec = combine(answers.get(f"{key}__fwd"), answers.get(f"{key}__rev"))
            value = (answers.get(f"{key}__value") or {}).get("noul")
            scratch = (answers.get(f"{key}__scratch") or {}).get("noul")
            rec["nouls"] = {"main_lacks_wanted_work": value, "scratch_or_temp": scratch}
            if verdict in DELETE_ANSWERS and isinstance(value, (int, float)) and value >= VALUE_VETO:
                verdict = "unsure"
                rec["veto"] = f"value Noul {value:.2f} >= {VALUE_VETO}"
            if verdict == "unjudged" and res.get("judgment") not in (None, "unjudged"):
                verdict = "unsure"  # the screen answered; a failed detail never turns into a delete
            res.update({"judgment": verdict, "detail": rec, "provider": resp.get("provider")})
            results[sha] = res
        for sha, twin in twin_of.items():
            results[sha] = {**results.get(twin, {"judgment": "unjudged"}), "same_evidence_as": twin}
        for sha in tips:
            results.setdefault(sha, {"judgment": "unjudged", "why": "not sent"})
        return results


# ---------------------------------------------------------------------------
# act
# ---------------------------------------------------------------------------


def separate_mount(path: Path) -> bool:
    p = path.resolve()
    while not os.path.ismount(p):
        p = p.parent
    return str(p) != "/"


def default_backup_dir(name: str) -> Path:
    cold = Path.home() / "cold"
    if not cold.is_dir() or not separate_mount(cold):
        raise TriageError(f"{cold} is missing or not on its mounted volume; pass --backup-dir")
    return cold / name / "branch-backups"


def write_private(path: Path, text: str) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(text)
    os.chmod(path, 0o600)


def make_bundle(git: Git, targets: list[Target], path: Path) -> set[tuple[str, str]]:
    """Write and verify a bundle; return the (sha, ref) pairs it holds."""
    path.parent.mkdir(parents=True, exist_ok=True)
    git.run("bundle", "create", str(path), *[t.ref for t in targets], timeout=1800)
    os.chmod(path, 0o600)
    git.run("bundle", "verify", str(path), timeout=1800)
    heads = set()
    for line in git.out("bundle", "list-heads", str(path)).splitlines():
        sha, _, ref = line.partition(" ")
        heads.add((sha, ref))
    return heads


def restore_cmd(bundle: Path, t: Target) -> str:
    return f"git fetch {bundle} {t.ref}:refs/heads/{t.name}"


def delete_targets(git: Git, targets: list[Target], bundled: set[tuple[str, str]]) -> dict[str, str]:
    """Delete only refs whose current tip still equals the bundled tip. Returns label -> outcome."""
    outcome: dict[str, str] = {}
    now_local = local_heads(git)
    now_wt = worktree_branches(git)
    remote_now = remote_heads(git) or {}
    remote_del: list[Target] = []
    for t in targets:
        if (t.sha, t.ref) not in bundled:
            outcome[t.label] = "kept: not in bundle"
            continue
        if t.side == "local":
            if now_local.get(t.name) != t.sha:
                outcome[t.label] = "kept: tip moved"
            elif t.name in now_wt:
                outcome[t.label] = "kept: now checked out in a worktree"
            else:
                proc = git.run("branch", "-D", t.name, check=False)
                outcome[t.label] = "deleted" if proc.returncode == 0 else f"failed: {proc.stderr.strip()[:120]}"
        else:
            if remote_now.get(t.name) != t.sha:
                outcome[t.label] = "kept: remote tip moved"
            else:
                remote_del.append(t)
    for i in range(0, len(remote_del), PUSH_BATCH):
        chunk = remote_del[i : i + PUSH_BATCH]
        leases = [f"--force-with-lease=refs/heads/{t.name}:{t.sha}" for t in chunk]
        proc = git.run(
            "push", "--porcelain", *leases, REMOTE, "--delete", *[t.name for t in chunk], check=False, timeout=600
        )
        status = {}
        for line in proc.stdout.splitlines():
            parts = line.split("\t")
            if len(parts) >= 2 and parts[1].startswith(":refs/heads/"):
                status[parts[1].removeprefix(":refs/heads/")] = parts[0]
        for t in chunk:
            flag = status.get(t.name)
            outcome[t.label] = "deleted" if flag == "-" else f"failed: push flag {flag!r} {proc.stderr.strip()[:80]}"
    return outcome


# ---------------------------------------------------------------------------
# report
# ---------------------------------------------------------------------------


def what_it_adds(ev: dict[str, Any]) -> str:
    subj = "; ".join(ev.get("subjects", [])[:3])
    return f"{ev.get('commits_ahead', 0)} commits ({ev.get('diff_stat', '').strip()}): {subj}"[:240]


def probs_text(rec: dict[str, Any]) -> str:
    parts = []
    for stage in ("screen", "detail"):
        r = rec.get(stage)
        if isinstance(r, dict):
            f, b = r.get("forward", {}), r.get("reversed", {})
            parts.append(
                f"{stage} fwd={f.get('choice')} {f.get('probabilities')} rev={b.get('choice')} {b.get('probabilities')}"
            )
            if r.get("nouls"):
                parts.append(f"nouls={r['nouls']}")
    return " | ".join(parts) or rec.get("why", "")


def build_plan(data: dict[str, Any], judgments: dict[str, dict]) -> None:
    for t in data["targets"]:
        if t.cls == "PROTECTED":
            t.verdict = "keep"
        elif t.cls == "MERGED":
            t.verdict = "delete"
        else:
            t.judgment = judgments.get(t.sha, {}).get("judgment", "unjudged")
            t.verdict = "delete" if t.judgment in DELETE_ANSWERS else "keep"
    # One name, one fate: when the local or origin copy of a name is kept, keep both.
    kept = {t.name for t in data["targets"] if t.cls == "UNMERGED" and t.verdict == "keep"}
    for t in data["targets"]:
        if t.cls == "UNMERGED" and t.verdict == "delete" and t.name in kept:
            t.verdict = "keep"
            t.reasons.append("other copy of this name is kept")


def summarize(data: dict[str, Any]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for t in data["targets"]:
        key = t.cls if t.cls != "UNMERGED" else f"UNMERGED:{t.judgment or 'unjudged'}"
        counts[key] = counts.get(key, 0) + 1
    counts["to_delete"] = sum(t.verdict == "delete" for t in data["targets"])
    return counts


def report_json(
    repo: str, data: dict, judgments: dict, judge: Judge | None, bundle: Path | None, outcome: dict
) -> dict:
    tips = data["tips"]
    rows = []
    for t in data["targets"]:
        row = {**asdict(t), "label": t.label}
        if t.cls == "UNMERGED":
            ev = tips[t.sha]
            row["commits_ahead"] = ev.get("commits_ahead")
            row["last_subject"] = (ev.get("subjects") or [""])[0]
            row["what_it_adds"] = what_it_adds(ev)
        if bundle and t.verdict == "delete":
            row["restore"] = restore_cmd(bundle, t)
        if t.label in outcome:
            row["outcome"] = outcome[t.label]
        rows.append(row)
    return {
        "repo": repo,
        "generated": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "default_branch": data["default"],
        "gh_available": data["gh_available"],
        "counts": summarize(data),
        "bundle": str(bundle) if bundle else None,
        "targets": rows,
        "judgments": judgments,
        "decisions": {
            "requests": judge.requests if judge else [],
            "est_tokens": judge.spent_est if judge else 0,
            "reported_input_tokens": judge.spent_reported if judge else 0,
        },
    }


def print_human(rep: dict) -> None:
    print(f"repo {rep['repo']} (default {rep['default_branch']}, gh {'ok' if rep['gh_available'] else 'unavailable'})")
    for k, v in sorted(rep["counts"].items()):
        print(f"  {k}: {v}")
    keep = [r for r in rep["targets"] if r["cls"] == "UNMERGED" and r["verdict"] == "keep"]
    if keep:
        print("\nkept unmerged (salvage / unsure / unjudged):")
        print("| branch | judgment | what it adds | decisions |")
        print("|---|---|---|---|")
        for r in keep:
            j = rep["judgments"].get(r["sha"], {})
            print(f"| {r['label']} | {r['judgment']} | {r.get('what_it_adds', '')} | {probs_text(j)} |")
    dels = [r for r in rep["targets"] if r["verdict"] == "delete"]
    if dels:
        print("\ndelete:")
        for r in dels:
            extra = (
                f" [{r['judgment']}] {r.get('commits_ahead')} commits, last: {r.get('last_subject', '')[:70]}"
                if r["cls"] == "UNMERGED"
                else f" [{r['reasons'][0] if r['reasons'] else ''}]"
            )
            out = f" -> {r['outcome']}" if r.get("outcome") else ""
            print(f"  {r['label']}{extra}{out}")
    d = rep["decisions"]
    providers = sorted({q.get("provider") for q in d["requests"] if q.get("provider")})
    print(
        f"\ndecisions: {len(d['requests'])} requests, est {d['est_tokens']} tokens, reported input {d['reported_input_tokens']}, providers {providers}"
    )
    if rep.get("bundle"):
        print(f"bundle: {rep['bundle']}")


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------


def main(argv: list[str] | None = None, *, evaluate=None, now: float | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--repo", required=True, type=Path)
    ap.add_argument("--apply", action="store_true", help="back up then delete; default is a dry run")
    ap.add_argument("--no-judge", action="store_true", help="skip decisions; unmerged branches are kept")
    ap.add_argument("--reuse-report", type=Path, help="reuse judgments (by tip SHA) from an earlier report")
    ap.add_argument("--recent-days", type=int, default=RECENT_DAYS)
    ap.add_argument("--max-run-tokens", type=int, default=DEFAULT_RUN_TOKENS)
    ap.add_argument("--timeout", type=float, default=120.0)
    ap.add_argument("--backup-dir", type=Path, help="default ~/cold/<repo>/branch-backups (must be the mounted volume)")
    ap.add_argument("--report", type=Path, help="also write the JSON report here (chmod 600)")
    ap.add_argument("--no-gh", action="store_true", help=argparse.SUPPRESS)
    args = ap.parse_args(argv)

    repo = args.repo.resolve()
    forbidden = git_forbidden(repo)
    if forbidden:
        print(
            f"refused: {forbidden} forbids git commands in this tree. Run the triage in the project's dev clone.",
            file=sys.stderr,
        )
        return 3
    try:
        os.nice(10)
    except OSError:
        pass
    now = now if now is not None else time.time()
    git = Git(repo)
    try:
        name = repo_name(git)
        backup_dir = args.backup_dir or (default_backup_dir(name) if args.apply else None)
        data = gather(git, recent_days=args.recent_days, now=now, use_gh=not args.no_gh)
        prior = None
        if args.reuse_report:
            prior = json.loads(args.reuse_report.read_text(encoding="utf-8")).get("judgments", {})
        judge = None
        judgments: dict[str, dict] = {}
        if data["tips"] and not args.no_judge:
            judge = Judge(data["main"], max_run_tokens=args.max_run_tokens, timeout=args.timeout, evaluate=evaluate)
            judgments = judge.run(data["tips"], prior)
        elif prior:
            judgments = {sha: prior[sha] for sha in data["tips"] if sha in prior}
        build_plan(data, judgments)
        to_delete = [t for t in data["targets"] if t.verdict == "delete"]
        bundle = None
        outcome: dict[str, str] = {}
        stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(now))
        if args.apply and to_delete:
            bundle = backup_dir / f"{stamp}.bundle"
            bundled = make_bundle(git, to_delete, bundle)
            rep = report_json(name, data, judgments, judge, bundle, outcome)
            write_private(backup_dir / f"{stamp}-report.json", json.dumps(rep, indent=1))
            outcome = delete_targets(git, to_delete, bundled)
        rep = report_json(name, data, judgments, judge, bundle, outcome)
        if bundle:
            write_private(backup_dir / f"{stamp}-report.json", json.dumps(rep, indent=1))
        if args.report:
            args.report.parent.mkdir(parents=True, exist_ok=True)
            write_private(args.report, json.dumps(rep, indent=1))
        if not args.apply:
            print("DRY RUN: nothing deleted\n")
        print_human(rep)
    except TriageError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
