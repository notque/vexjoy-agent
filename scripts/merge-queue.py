#!/usr/bin/env python3
"""Merge queue: the only writer to the target branch of `origin`.

Agents submit commits. `run` replays them on the current origin tip, gates the
exact commit it will push, and pushes it as a fast-forward. A failing batch is
cut in half until one entry fails alone; that entry bounces and the rest land.

Usage:
    python3 scripts/merge-queue.py submit --repo DIR --ref REF [--core]
    python3 scripts/merge-queue.py run --repo DIR
    python3 scripts/merge-queue.py status --repo DIR

The config is `.vexjoy-queue.json` at the root of the target branch on origin.
Origin's default branch says which branch that is (`main` when it has none).

State lives under $VEXJOY_QUEUE_DIR (default ~/.cache/vexjoy/queue), one
directory per origin URL. `events.jsonl` there is the whole state: `status` and
a restarted `run` replay it. `store.git` is a private repository, so the user's
checkout is only ever read. Needs a POSIX system and git 2.43 or newer.

Exit codes:
    0 -- submitted, or everything queued landed
    1 -- an entry bounced, or the queue stopped and left entries queued
    2 -- wrong use, a refused ref, or a missing or invalid config
"""

from __future__ import annotations

import argparse
import contextlib
import ctypes
import fcntl
import hashlib
import json
import math
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import uuid
from datetime import datetime, timezone
from fnmatch import fnmatchcase
from pathlib import Path
from typing import IO, Any

sys.path.insert(0, str(Path(__file__).resolve().parent))  # planted-bug: ok - position only
from lib.marked_processes import marked

CONFIG_NAME = ".vexjoy-queue.json"
BATCH_SIZE = 3
DEFAULT_TIMEOUT_S = 3600
DEFAULT_POLL_S = "20"
NO_ATTRIBUTES = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"  # git's empty tree
TAIL_CHARS = 2000
# Set by git when a hook or alias calls this script; they would redirect every git call here.
REPO_ENV = {
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_INDEX_FILE",
    "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_COMMON_DIR",
    "GIT_NAMESPACE",
    "GIT_PREFIX",
}
ENV = {k: v for k, v in os.environ.items() if k not in REPO_ENV}


class UsageError(Exception):
    """Wrong use, a refused ref, or a bad config: exit 2."""


class QueueStop(Exception):
    """The queue cannot go on. Entries stay queued: exit 1."""


class Unfit(Exception):
    """An entry that cannot be replayed on the given commit."""


class AddsNothing(Unfit):
    """Every change of the entry is already there."""


def _tail(text: str) -> str:
    return text.strip()[-TAIL_CHARS:]


def git_raw(cwd: Path, *args: str, stdin: bytes | None = None) -> subprocess.CompletedProcess[bytes]:
    env = {**ENV, "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"}
    feed: dict[str, Any] = {"stdin": subprocess.DEVNULL} if stdin is None else {"input": stdin}
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, env=env, **feed)


def git(cwd: Path, *args: str, stdin: bytes | None = None) -> str:
    res = git_raw(cwd, *args, stdin=stdin)
    if res.returncode:
        raise QueueStop(f"git {args[0]} failed: {_git_error(res)}")
    return res.stdout.decode("utf-8", "replace").strip()


def _git_error(res: subprocess.CompletedProcess[bytes]) -> str:
    """Stderr without the credentials an https remote URL can carry."""
    return _tail(re.sub(r"://[^/@\s]+@", "://<redacted>@", res.stderr.decode("utf-8", "replace")))


def adopt_orphans(on: bool) -> None:
    """Make Linux hand this process every descendant whose parent dies, so a daemon cannot slip away."""
    if sys.platform == "linux":
        ctypes.CDLL(None).prctl(36, int(on), 0, 0, 0)  # PR_SET_CHILD_SUBREAPER


def _processes() -> list[tuple[int, int, str]]:
    """The pid, parent pid, and state of every process."""
    if sys.platform != "linux":  # planted-bug: ok - macOS only, and CI runs these tests there
        out = subprocess.run(["ps", "-A", "-o", "pid=,ppid=,stat="], capture_output=True, text=True, check=True).stdout
        return [(int(pid), int(ppid), state) for pid, ppid, state in map(str.split, out.splitlines())]
    found = []
    for stat in Path("/proc").glob("[0-9]*/stat"):
        with contextlib.suppress(OSError):  # it ended meanwhile
            state, ppid = stat.read_bytes().rpartition(b")")[2].split()[:2]
            found.append((int(stat.parent.name), int(ppid), state.decode()))
    return found


def kill_children(proc: subprocess.Popen[bytes], mark: str) -> None:
    """Kill `proc` and every other descendant, whatever process group or session it moved to.

    Only Linux hands over orphans. Elsewhere the *mark* in their environment finds them.
    """
    deadline = time.monotonic() + 10
    while True:  # again, for what a process started just before it died
        family = {os.getpid()}
        table = _processes()
        while more := {pid for pid, ppid, _ in table if ppid in family} - family:
            family |= more
        living = [pid for pid, _, state in table if pid in family and pid != os.getpid() and state[0] != "Z"]
        left = [pid for pid in marked(mark) if pid not in living]
        for pid in living + left:
            with contextlib.suppress(ProcessLookupError):
                os.kill(pid, signal.SIGKILL)
        proc.poll()  # before the loop below can take its exit code
        try:
            while os.waitpid(-1, os.WNOHANG)[0]:  # planted-bug: ok - the listing below finds what is left
                pass
        except ChildProcessError:
            if not left:
                return  # no child is left: the kernel's word, where a listing can miss a fork
        if time.monotonic() > deadline:
            raise QueueStop(f"gate processes would not stop: {living + left}")
        time.sleep(0.01)


def take_lock(path: Path, wait: bool) -> IO[str] | None:
    """Lock a file until it is closed. The kernel drops the lock when the process dies."""
    handle = path.open("a")
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
    except BlockingIOError:
        handle.close()
        return None
    return handle


def parse_config(text: str) -> dict[str, Any]:
    """Validate the config. Anything that could let an ungated commit through is an error."""

    def need(ok: bool, what: str) -> None:
        if not ok:
            raise UsageError(f"invalid {CONFIG_NAME}: {what}")

    def is_names(value: Any) -> bool:
        return isinstance(value, list) and all(isinstance(v, str) and v for v in value)

    try:
        cfg = json.loads(text)
    except ValueError as exc:
        raise UsageError(f"invalid {CONFIG_NAME}: {exc}")
    need(isinstance(cfg, dict), "not an object")
    cfg = {"core": [], "timeout_s": DEFAULT_TIMEOUT_S, **cfg}
    need(isinstance(cfg.get("branch"), str) and bool(cfg["branch"]), "branch must be a name")
    need(is_names(cfg["core"]), "core must be a list of globs")
    limit = cfg["timeout_s"]
    need(type(limit) in (int, float) and math.isfinite(limit) and limit > 0, "timeout_s must be above zero")
    gate = cfg.get("gate")
    need(isinstance(gate, dict) and gate.get("type") in ("command", "github"), "gate.type must be command or github")
    if gate["type"] == "command":
        need(isinstance(gate.get("command"), str) and bool(gate["command"].strip()), "gate.command must be a command")
        try:
            groups = re.compile(gate["count_pattern"]).groups
        except (KeyError, TypeError, re.error):
            groups = 0
        need(groups > 0, "gate.count_pattern must be a pattern with a group for the count")
    else:
        repo = gate.get("repo")
        need(isinstance(repo, str) and bool(re.fullmatch(r"[\w.-]+/[\w.-]+", repo)), "gate.repo must be ACCOUNT/NAME")
        need(is_names(gate.get("required")) and bool(gate["required"]), "gate.required must name at least one check")
    return cfg


class Queue:
    """The state of one origin: its event log and its private repository."""

    def __init__(self, repo: Path) -> None:
        top = git_raw(repo, "rev-parse", "--path-format=absolute", "--git-common-dir")
        url = git_raw(repo, "remote", "get-url", "origin")
        if top.returncode or url.returncode:
            raise UsageError(f"{repo} is not a git repository with an origin: {_git_error(top) or _git_error(url)}")
        self.repo = repo
        self.user_git = Path(os.fsdecode(top.stdout.rstrip(b"\n")))
        self.url = self._absolute(url)
        self.push_url = self._absolute(git_raw(repo, "remote", "get-url", "--push", "origin"))
        base = Path(os.environ.get("VEXJOY_QUEUE_DIR") or Path.home() / ".cache/vexjoy/queue").absolute()
        # The hash separates origins; the name is for people. Never the whole URL: it can hold a token.
        name = re.sub(r"[^\w.-]", "-", self.url.rstrip("/").rsplit("/", 1)[-1])
        self.dir = base / f"{name}-{hashlib.sha256(self.url.encode()).hexdigest()[:12]}"
        self.store = self.dir / "store.git"
        self.events_path = self.dir / "events.jsonl"

    def _absolute(self, res: subprocess.CompletedProcess[bytes]) -> str:
        url = os.fsdecode(res.stdout.rstrip(b"\n"))
        local = self.user_git.parent / url
        return os.path.abspath(local) if local.exists() else url

    def make_dir(self) -> None:
        self.dir.mkdir(mode=0o700, parents=True, exist_ok=True)

    def open_store(self, stale_locks: tuple[str, ...]) -> None:
        """Create or repair the private repository. The caller holds submit.lock."""
        for pattern in stale_locks:  # left by a killed git; the process behind it held a lock we now hold
            for path in list(self.store.glob(pattern)):
                path.unlink(missing_ok=True)  # planted-bug: ok - only a lock that goes away by itself
        git(self.dir, "init", "-q", "--bare", str(self.store))
        git(self.store, "config", "remote.origin.url", self.url)
        git(self.store, "config", "remote.origin.pushurl", self.push_url)
        git(self.store, "config", "gc.autoDetach", "false")
        # Protocol 2 serves a commit that no branch points at.
        git(self.store, "config", "protocol.version", "2")

    # --- events -------------------------------------------------------------

    def log(self, event: str, **fields: Any) -> None:
        record = {"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"), "event": event, **fields}
        with self.events_path.open("a+b") as handle:
            torn = b""
            if handle.seek(0, os.SEEK_END):  # a killed writer can leave half a line: end it first
                handle.seek(-1, os.SEEK_END)
                torn = b"" if handle.read(1) == b"\n" else b"\n"
            handle.write(torn + json.dumps(record).encode() + b"\n")
            handle.flush()
            os.fsync(handle.fileno())

    def events(self) -> list[dict[str, Any]]:
        found = []
        with contextlib.suppress(FileNotFoundError):
            for line in self.events_path.read_bytes().splitlines():
                with contextlib.suppress(ValueError):  # a half-written line never took effect
                    found.append(json.loads(line))
        return found

    def entries(self) -> dict[str, dict[str, Any]]:
        """Every entry by id, in submit order."""
        out: dict[str, dict[str, Any]] = {}
        for ev in self.events():
            if ev["event"] == "submitted":
                out[ev["id"]] = {
                    "id": ev["id"],
                    "sha": ev["sha"],
                    "state": "queued",
                    "reason": None,
                    "landed_as": [],
                    "core": ev["core"],
                }
            elif ev["event"] == "landed":
                out[ev["id"]].update(state="landed", landed_as=ev["landed_as"])
            elif ev["event"] == "bounced":
                out[ev["id"]].update(state="bounced", reason=ev["reason"])
        return out

    # --- origin -------------------------------------------------------------

    def fetch(self, branch: str, ref: str) -> str:
        res = git_raw(self.store, "fetch", "-q", "--no-tags", "origin", f"+refs/heads/{branch}:{ref}")
        if b"couldn't find remote ref" in res.stderr:
            raise UsageError(f"origin has no branch {branch}")
        if res.returncode:
            raise QueueStop(f"cannot fetch {branch} from origin: {_git_error(res)}")
        return git(self.store, "rev-parse", ref)

    def target(self, prefix: str) -> tuple[str, dict[str, Any]]:
        """Fetch the target branch under `prefix`. Return its tip and the config it holds."""
        listed = git(self.store, "ls-remote", "--symref", "origin", "HEAD")
        head = re.search(r"^ref: refs/heads/(.+)\tHEAD$", listed, re.MULTILINE)
        branch = head[1] if head else "main"
        for _ in range(2):
            tip = self.fetch(branch, prefix + branch)
            shown = git_raw(self.store, "show", f"{tip}:{CONFIG_NAME}")
            if shown.returncode:
                raise UsageError(f"no {CONFIG_NAME} on origin branch {branch}")
            cfg = parse_config(shown.stdout.decode("utf-8", "replace"))
            if cfg["branch"] == branch:
                return tip, cfg
            branch = cfg["branch"]
        raise UsageError(f"invalid {CONFIG_NAME}: the one on the target branch names another branch, {branch}")

    # --- replay -------------------------------------------------------------

    def merge_tree(self, attributes: str, *args: str) -> tuple[str, list[str]]:
        """Merge without a checkout. Return the tree and the conflicted files.

        `attributes` is the tree whose .gitattributes apply: a checkout uses the side merged into,
        but a bare repository uses its own HEAD, which says nothing about this merge.
        """
        command = ("merge-tree", "--write-tree", "--name-only", "--no-messages", "-z")
        res = git_raw(self.store, f"--attr-source={attributes}", *command, *args)
        if res.returncode not in (0, 1):
            raise QueueStop(f"git merge-tree failed (needs git 2.43 or newer): {_git_error(res)}")
        tree, *files = os.fsdecode(res.stdout).split("\0")
        return tree, [f for f in files if f] or ["(unnamed)"] if res.returncode else []

    def tree(self, commit: str) -> str:
        return git(self.store, "rev-parse", f"{commit}^{{tree}}")

    def changed(self, old: str, new: str) -> set[str]:
        """The paths that differ between two trees."""
        res = git_raw(self.store, "diff-tree", "-r", "--no-renames", "--name-only", "-z", old, new)
        if res.returncode:
            raise QueueStop(f"git diff-tree failed: {_git_error(res)}")
        return {path for path in os.fsdecode(res.stdout).split("\0") if path}

    def is_in(self, commit: str, tip: str) -> bool:
        return git_raw(self.store, "merge-base", "--is-ancestor", commit, tip).returncode == 0

    def landed_copies(self, base: str, commits: list[str], fresh: dict[str, str]) -> dict[str, str]:
        """The newest copy in `base` of each commit that the queue replayed before. `fresh` holds this batch's."""
        found = {}
        for ev in self.events():
            if ev["event"] == "pushing":
                pairs = ev.get("copies", {})
                found.update({c: pairs[c] for c in commits if c in pairs and self.is_in(pairs[c], base)})
        return {**found, **{c: fresh[c] for c in commits if c in fresh}}

    def undone(self, copy: str, base: str, own: set[str]) -> bool:
        """Whether the branch took back any part of a landed copy, and did not restore it.

        The content of `base` alone cannot tell a change that was built upon from one that
        was reverted and then edited, so this looks at each later commit on the same files.
        A part is gone where the file is back at what it was before the copy. What the
        entry's `own` later commits took back is by design. A merge driver such as union
        would hide that a line was built upon, so none applies here.
        """
        paths = self.changed(f"{copy}^", copy)
        limit = ["--", *paths] if len(paths) < 1000 else []  # planted-bug: ok - keeps the command line short
        walk = ("rev-list", "--reverse", "--topo-order", "--first-parent", f"{copy}..{base}", *limit)
        gone = False
        by_design: set[str] = set()
        for at in git(self.store, "--literal-pathspecs", *walk).split() if paths else []:
            tree, clash = self.merge_tree(NO_ATTRIBUTES, "-Xours", f"--merge-base={copy}^", at, copy)
            missing = self.changed(at, tree) - set(clash)
            if at in own:
                by_design |= missing
            elif missing - by_design:
                gone = True
            elif gone:
                gone = self.merge_tree(NO_ATTRIBUTES, f"--merge-base={copy}^", at, copy) != (self.tree(at), [])
        return gone

    def replay(self, base: str, sha: str, fresh: dict[str, str]) -> tuple[dict[str, str], list[str]]:
        """Copy the commits that `sha` adds onto `base`, oldest first, without merge commits.

        Return the copies by original, and the commits left out because `base` has their change.
        A copy keeps author, committer, and message byte for byte, so the same
        entry on the same base always gives the same commit.
        """

        def unfit(why: str) -> Unfit:
            whole = git_raw(self.store, f"--attr-source={base}", "merge-tree", "--write-tree", base, sha)
            if whole.returncode == 0 and whole.stdout.decode().strip() == self.tree(base):
                return AddsNothing("adds nothing to the target branch")
            return Unfit(why)

        for merge in git(self.store, "rev-list", "--merges", f"{base}..{sha}").split():
            parents = git(self.store, "rev-parse", f"{merge}^@").split()
            tree, clash = self.merge_tree(parents[0], *parents) if len(parents) == 2 else ("", [])
            if clash or tree != self.tree(merge):
                raise unfit(f"merge commit {merge[:12]} holds changes of its own that a replay would lose: rebase it")
        commits = git(self.store, "rev-list", "--reverse", "--topo-order", "--no-merges", f"{base}..{sha}").split()
        landed = self.landed_copies(base, commits, fresh)
        copies: dict[str, str] = {}
        there: list[str] = []
        redo: set[str] = set()  # files with a change to land again: later changes to them must follow
        head = base
        for commit in commits:
            if commit in landed:
                paths = self.changed(f"{landed[commit]}^", landed[commit])
                if not paths & redo and not self.undone(landed[commit], base, set(landed.values())):
                    there.append(commit)
                    continue
                redo |= paths
            parent = git(self.store, "rev-parse", f"{commit}^@")
            if not parent:
                raise unfit(f"commit {commit[:12]} starts a history of its own and cannot be replayed")
            tree, clash = self.merge_tree(head, f"--merge-base={parent}", head, commit)
            if clash:
                why = f"commit {commit[:12]} conflicts in {', '.join(clash)}".encode(errors="replace").decode()
                raise Unfit(why) if redo else unfit(why)
            if tree == self.tree(head) and self.tree(commit) != self.tree(parent):
                there.append(commit)  # a commit that was empty from the start is kept
                continue
            new = commit
            if parent != head:
                raw = git_raw(self.store, "cat-file", "commit", commit).stdout
                header, _, message = raw.partition(b"\n\n")
                kept = [ln for ln in header.split(b"\n") if ln.startswith((b"author ", b"committer ", b"encoding "))]
                lines = [f"tree {tree}".encode(), f"parent {head}".encode(), *kept, b"", message]
                new = git(self.store, "hash-object", "-t", "commit", "-w", "--stdin", stdin=b"\n".join(lines))
            copies[commit] = head = new
        if self.tree(head) == self.tree(base):
            raise AddsNothing("adds nothing to the target branch")
        return copies, there

    def touches(self, base: str, head: str, globs: list[str]) -> bool:
        out = git(self.store, "log", "--format=", "--name-only", "--no-renames", "-z", f"{base}..{head}")
        return any(fnmatchcase(path.strip("\n"), glob) for path in out.split("\0") for glob in globs)

    # --- gate ---------------------------------------------------------------

    def gate(self, cfg: dict[str, Any], sha: str) -> tuple[bool | None, str]:
        """Gate one commit. Return pass, fail, or None for a gate that gave no verdict, and what it showed."""
        self.log("gate_started", sha=sha)
        check = self._gate_command if cfg["gate"]["type"] == "command" else self._gate_github
        ok, shown = check(cfg["gate"], cfg["timeout_s"], sha)
        self.log({True: "gate_passed", False: "gate_failed", None: "gate_silent"}[ok], sha=sha, output=shown)
        return ok, shown

    def _gate_command(self, gate: dict[str, Any], timeout_s: float, sha: str) -> tuple[bool | None, str]:
        work = self.dir / "work"
        work.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=work, ignore_cleanup_errors=True) as tmp, tempfile.TemporaryFile() as out:
            checkout = Path(tmp) / "checkout"
            git(work, "clone", "-q", "--shared", "--no-checkout", str(self.store), str(checkout))
            git(checkout, "checkout", "-q", "--detach", sha)
            gate_id = uuid.uuid4().hex
            adopt_orphans(True)  # only now: a helper that git leaves running is not ours to kill
            try:
                proc = subprocess.Popen(
                    gate["command"],
                    shell=True,
                    cwd=checkout,
                    env={**ENV, "QUEUE_SHA": sha, "QUEUE_GATE_ID": gate_id},
                    stdin=subprocess.DEVNULL,
                    stdout=out,
                    stderr=subprocess.STDOUT,
                    start_new_session=True,
                )
            except OSError as exc:
                raise QueueStop(f"the gate could not start: {exc}")
            timed_out = False
            try:
                proc.wait(timeout_s)
            except subprocess.TimeoutExpired:
                timed_out = True
            finally:  # also ends what the gate left running in the background
                kill_children(proc, f"QUEUE_GATE_ID={gate_id}")
                adopt_orphans(False)
            out.seek(0)
            text = out.read().decode("utf-8", "replace")
        if timed_out:
            return None, f"the gate timed out after {timeout_s:g}s on {sha[:12]}:\n{_tail(text)}"
        if proc.returncode in (126, 127):  # the shell's codes for a command it cannot run
            return None, f"the gate could not start on {sha[:12]} (exit {proc.returncode}):\n{_tail(text)}"
        if proc.returncode:
            return False, f"gate failed (exit {proc.returncode}):\n{_tail(text)}"
        counts = [m[1] or "" for m in re.finditer(gate["count_pattern"], text)]
        if not any(c.isdecimal() and int(c) > 0 for c in counts):
            return False, f"gate exited 0 but count_pattern found no number above zero:\n{_tail(text)}"
        return True, _tail(text)

    def _gate_github(self, gate: dict[str, Any], timeout_s: float, sha: str) -> tuple[bool | None, str]:
        branch = f"queue/{sha[:12]}-{uuid.uuid4().hex[:8]}"
        self.log("queue_branch_created", branch=branch, sha=sha)  # first, so a killed run is cleaned up later
        try:
            # GitHub keeps the checks of an earlier try or a pull request. They must not answer for this one.
            old = self._old_checks(gate, timeout_s, sha)
            if old is None:
                return None, f"the gate timed out: GitHub did not list the earlier checks of {sha[:12]}"
            git(self.store, "push", "-q", "origin", f"{sha}:refs/heads/{branch}")
            return self._poll_checks(gate, timeout_s, sha, old)
        finally:
            self.delete_branch(branch)

    def delete_branch(self, branch: str) -> None:
        ref = f"refs/heads/{branch}"
        res = git_raw(self.store, "push", "-q", "origin", f":{ref}")
        if res.returncode:
            left = git_raw(self.store, "ls-remote", "origin", ref)
            if left.returncode or left.stdout.strip():
                print(f"could not delete {branch}, the next run retries: {_git_error(res)}", file=sys.stderr)
                return
        self.log("queue_branch_deleted", branch=branch)

    def _old_checks(self, gate: dict[str, Any], timeout_s: float, sha: str) -> int | None:
        """The highest check id that this commit has before the push, or None when GitHub gave no answer in time."""
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            try:
                return max((run["id"] for run in self._check_runs(gate["repo"], sha, deadline)), default=0)
            except FileNotFoundError:
                raise QueueStop("the gate could not start: gh is not installed")
            except (subprocess.SubprocessError, ValueError, KeyError, TypeError, AttributeError) as exc:
                if "No commit found for SHA" in (getattr(exc, "stderr", None) or ""):
                    return 0  # GitHub's 422 for a commit that nobody pushed yet, so nothing checked it
                time.sleep(min(poll_seconds(), max(0.0, deadline - time.monotonic())))
        return None

    def _poll_checks(self, gate: dict[str, Any], timeout_s: float, sha: str, old: int) -> tuple[bool | None, str]:
        deadline = time.monotonic() + timeout_s
        while True:
            newest: dict[str, dict[str, Any]] = {}
            trouble = ""
            try:
                for run in self._check_runs(gate["repo"], sha, deadline):
                    if run.get("head_sha", sha) == sha and run["id"] > newest.get(run["name"], {"id": old})["id"]:
                        newest[run["name"]] = run
            except FileNotFoundError:
                raise QueueStop("the gate could not start: gh is not installed")
            except (subprocess.SubprocessError, ValueError, KeyError, TypeError, AttributeError) as exc:
                newest = {}  # a partial answer proves nothing
                trouble = f"\nlast gh error: {_tail(getattr(exc, 'stderr', None) or repr(exc))}"
            state = {}
            for name in gate["required"]:
                run = newest.get(name, {"status": "missing"})
                state[name] = str(run.get("conclusion")) if run["status"] == "completed" else "pending"
            shown = "\n".join(f"{n}: {s} {newest.get(n, {}).get('html_url') or ''}".rstrip() for n, s in state.items())
            if all(s == "success" for s in state.values()):
                return True, shown
            if any(s not in ("success", "pending") for s in state.values()):
                return False, f"required checks failed:\n{shown}"
            left = deadline - time.monotonic()
            if left <= 0:
                return None, f"the gate timed out after {timeout_s:g}s on {sha[:12]}:\n{shown}{trouble}"
            time.sleep(min(poll_seconds(), left))

    def _check_runs(self, repo: str, sha: str, deadline: float) -> list[dict[str, Any]]:
        url = f"repos/{repo}/commits/{sha}/check-runs?per_page=100"
        runs: list[dict[str, Any]] = []
        page = 1
        while True:
            res = subprocess.run(
                ["gh", "api", url if page == 1 else f"{url}&page={page}"],
                capture_output=True,
                text=True,
                check=True,
                env=ENV,
                stdin=subprocess.DEVNULL,
                timeout=max(1.0, deadline - time.monotonic()),
            )
            answer = json.loads(res.stdout)
            runs += answer["check_runs"]
            if not answer["check_runs"] or len(runs) >= answer.get("total_count", 0):
                return runs
            page += 1

    # --- landing ------------------------------------------------------------

    def recover(self, tip: str) -> None:
        """Record what an earlier push landed when its run died, or lost the answer, before it could say so."""
        entries = self.entries()
        for ev in self.events():
            if ev["event"] != "pushing" or all(entries[i]["state"] != "queued" for i in ev["landed_as"]):
                continue
            if self.is_in(ev["sha"], tip):
                left = {i: new for i, new in ev["landed_as"].items() if entries[i]["state"] == "queued"}
                self.land(left, ev.get("already_there", {}))
                entries = self.entries()

    def land(self, landed_as: dict[str, list[str]], already_there: dict[str, list[str]]) -> None:
        for entry_id, commits in landed_as.items():
            there = already_there.get(entry_id, [])
            self.log("landed", id=entry_id, landed_as=commits, already_there=there)
            note = f"; already there: {' '.join(c[:12] for c in there)}" if there else ""
            print(f"landed {entry_id} as {' '.join(c[:12] for c in commits)}{note}", flush=True)

    def bounce(self, entry_id: str, reason: str) -> None:
        self.log("bounced", id=entry_id, reason=reason)
        print(f"bounced {entry_id}: {reason}", flush=True)

    def work(self) -> bool:
        """Land or bounce until nothing is queued. Return whether everything landed."""
        clean = True
        limit = BATCH_SIZE
        good_tip = ""  # a target commit that the gate passed in this run
        broken_tip, broken = "", ""  # a target commit that the gate failed, and what it said
        waiting: set[str] = set()  # entries that cannot be judged on the broken tip
        while True:
            tip, cfg = self.target("refs/heads/")
            self.recover(tip)
            queued = [e for e in self.entries().values() if e["state"] == "queued"]
            if not queued:
                return clean
            if tip != broken_tip:
                waiting.clear()
            # On a broken target, look for the entry that mends it before giving up.
            queued = [e for e in queued if e["id"] not in waiting]
            if not queued:
                raise QueueStop(
                    f"{cfg['branch']} is broken: the gate also fails on the bare origin tip {tip[:12]}, "
                    f"so nothing bounced\n{broken}"
                )

            batch: dict[str, list[str]] = {}
            already_there: dict[str, list[str]] = {}
            copies: dict[str, str] = {}
            head = tip
            for entry in queued[:limit]:
                try:
                    new, there = self.replay(head, entry["sha"], copies)
                except Unfit as exc:
                    # Behind other entries this proves nothing yet: they may bounce. Judge it on the real tip.
                    if waiting and not batch:
                        waiting.add(entry["id"])  # it may build on an entry that waits
                    elif not batch:
                        self.bounce(entry["id"], str(exc))
                        clean = False
                    break
                alone = entry["core"] or self.touches(head, list(new.values())[-1], cfg["core"])
                if alone and batch:
                    break
                batch[entry["id"]] = list(new.values())
                already_there[entry["id"]] = there
                copies.update(new)
                head = batch[entry["id"]][-1]
                if alone:
                    break
            if not batch:
                continue

            self.log("batch_built", tip=tip, sha=head, ids=list(batch))
            ok, shown = self.gate(cfg, head)
            # Silence can be the gate's own fault. Ask it about the target first, or an outage costs a wait per split.
            if ok is None and tip not in (good_tip, broken_tip):
                tip_ok, tip_shown = self.gate(cfg, tip)
                if tip_ok is None:
                    raise QueueStop(tip_shown)
                if tip_ok:
                    good_tip = tip
                else:
                    broken_tip, broken = tip, tip_shown
            if not ok and len(batch) > 1:
                limit = len(batch) // 2
                self.log("batch_split", ids=list(batch), next_size=limit)
                continue
            if self.moved(tip):  # planted-bug: ok - saves work: the push and the bounce look again
                continue
            if ok:
                self.log("pushing", tip=tip, sha=head, landed_as=batch, copies=copies, already_there=already_there)
                res = git_raw(self.store, "push", "-q", "origin", f"{head}:refs/heads/{cfg['branch']}")
                if res.returncode:
                    if self.moved(tip):
                        continue
                    raise QueueStop(f"origin refused the push to {cfg['branch']}: {_git_error(res)}")
                self.land(batch, already_there)
                good_tip = head
            else:
                if tip not in (good_tip, broken_tip):
                    tip_ok, tip_shown = self.gate(cfg, tip)
                    if tip_ok is None:
                        raise QueueStop(tip_shown)
                    if not tip_ok:
                        broken_tip, broken = tip, tip_shown
                if tip == broken_tip:
                    waiting.update(batch)
                    self.log("target_broken", tip=tip, ids=list(batch))
                    limit = BATCH_SIZE
                    continue
                if self.moved(tip):
                    continue
                self.bounce(next(iter(batch)), shown)
                clean = False
            limit = BATCH_SIZE

    def moved(self, tip: str) -> bool:
        now = self.target("refs/heads/")[0]
        if now != tip:
            self.log("origin_moved", old=tip, new=now)
        return now != tip


def poll_seconds() -> float:
    raw = os.environ.get("VEXJOY_QUEUE_POLL_S") or DEFAULT_POLL_S
    try:
        value = float(raw)
    except ValueError:
        value = -1
    if not (math.isfinite(value) and value >= 0):
        raise UsageError(f"VEXJOY_QUEUE_POLL_S must be a number of seconds, not {raw!r}")
    return value


def cmd_submit(queue: Queue, ref: str, core: bool) -> int:
    found = git_raw(queue.repo, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}")
    if ref.startswith("-") or found.returncode:
        raise UsageError(f"no commit named {ref}")
    sha = found.stdout.decode().strip()
    queue.make_dir()
    with take_lock(queue.dir / "submit.lock", wait=True):
        queue.open_store(("config.lock", "refs/submit/**/*.lock", "refs/entries/*.lock"))
        tip, _ = queue.target("refs/submit/")
        git(queue.store, "fetch", "-q", "--no-tags", "--no-write-fetch-head", str(queue.user_git), sha)
        try:
            queue.replay(tip, sha, {})
        except AddsNothing as exc:
            raise UsageError(f"{ref} {exc}")
        except Unfit:
            pass  # what lands before it can still make it fit; `run` judges
        entry_id = f"{len(queue.entries()) + 1}-{sha[:8]}"
        git(queue.store, "update-ref", f"refs/entries/{entry_id}", sha)
        queue.log("submitted", id=entry_id, sha=sha, ref=ref, core=core)
    print(entry_id)
    return 0


def cmd_run(queue: Queue) -> int:
    poll_seconds()
    queue.make_dir()
    held = take_lock(queue.dir / "run.lock", wait=False)
    if held is None:
        print("another run is working on this origin", file=sys.stderr)
        return 1
    with held:
        # A polite kill, or Ctrl-C, unwinds, so the gate stops and its queue branch goes.
        for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            signal.signal(sig, lambda signum, _frame: sys.exit(128 + signum))
        with take_lock(queue.dir / "submit.lock", wait=True):
            queue.open_store(("**/*.lock",))
        shutil.rmtree(queue.dir / "work", ignore_errors=True)
        try:
            events = queue.events()
            gone = {ev["branch"] for ev in events if ev["event"] == "queue_branch_deleted"}
            for ev in events:
                if ev["event"] == "queue_branch_created" and ev["branch"] not in gone:
                    queue.delete_branch(ev["branch"])
            return 0 if queue.work() else 1
        except (QueueStop, UsageError) as exc:
            queue.log("stopped", reason=str(exc))
            raise


def cmd_status(queue: Queue) -> int:
    keys = ("id", "sha", "state", "reason", "landed_as")
    print(json.dumps({"entries": [{k: e[k] for k in keys} for e in queue.entries().values()]}, indent=2))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Land submitted commits on the target branch, gated and in order.")
    sub = parser.add_subparsers(dest="command", required=True)
    for name, text in (
        ("submit", "queue the commit a ref names now"),
        ("run", "gate and land until nothing is left to do"),
        ("status", "print every entry as JSON"),
    ):
        cmd = sub.add_parser(name, help=text)
        cmd.add_argument("--repo", type=Path, required=True, help="any checkout that has the origin")
        if name == "submit":
            cmd.add_argument("--ref", required=True, help="branch, tag, or commit to land")
            cmd.add_argument("--core", action="store_true", help="gate and land it alone")
    args = parser.parse_args(argv)
    try:
        queue = Queue(args.repo)
        if args.command == "submit":
            return cmd_submit(queue, args.ref, args.core)
        return cmd_run(queue) if args.command == "run" else cmd_status(queue)
    except UsageError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except QueueStop as exc:
        print(f"stopped: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
