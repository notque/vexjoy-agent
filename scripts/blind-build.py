#!/usr/bin/env python3
"""Prove that something was really built: independent builds, one hidden check, blind reviews.

An agent's report that work is done is a claim. This script replaces the claim with evidence:

  start    Freeze the brief and a hidden acceptance script. The script must FAIL on the starting code,
           or it proves nothing. Makes one separate clone per builder and prints each builder's prompt.
  collect  Snapshot what each builder really changed and run the acceptance script, the optional suite,
           and every accepted repro on it. No change counts as not built. Makes review copies under
           random labels, with no author, branch, or builder notes, and prints each reviewer's prompt.
  block    A reviewer's bug counts only when its repro script exits 42 here. Anything else is dropped.
  drop     Set aside a reproduced bug that breaks no requirement in the brief. Needs a reason.
  passed   Record that a reviewer finished the round, and what it ran.
  verdict  Pick the version that passes everything (smallest diff wins a tie), apply it, write the report.
  verify   The gate: exit 0 only when a verdict shipped and the acceptance script passes in the real tree.
  tokens   Record what one agent of this build used.
  log      One line per shipped build: tokens, bugs caught before landing, and fixes that its files needed later.
           The first number is the price and the last one is what the price should bring down.
  status, clean   Show the run; delete its clones and keep its report.

Modes: ``blind`` has two builders. ``review`` has one build, made in the repo itself (parallel workers on
separate parts, for example), and still needs the hidden check and two reviewers.

Exit codes: 0 pass, 1 the work or a claim did not hold up, 2 wrong use.
State lives in ``$VEXJOY_BUILD_DIR`` or ``~/.cache/vexjoy/builds``.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import random
import secrets
import shutil
import subprocess
import sys
import time
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from lib.script_loader import load_script_module

fcntl: Any
try:
    import fcntl
except ImportError:  # Windows
    import msvcrt

    fcntl = None

BUG_SHOWN = 42
MAX_REVIEW_ROUNDS = 2
REVIEWERS = 2
REPRO_TRIES = 3
TIMEOUT_S = 900
_WHO = {
    f"GIT_{role}_{field}": value
    for role in ("AUTHOR", "COMMITTER")
    for field, value in (("NAME", "dev"), ("EMAIL", "dev@localhost"), ("DATE", "2000-01-01T00:00:00Z"))
}


class UsageError(RuntimeError):
    """The command cannot run as asked."""


def _env(extra: dict[str, str] | None = None) -> dict[str, str]:
    """The environment without the variables git sets for hooks, which would redirect every git call."""
    return {
        **{k: v for k, v in os.environ.items() if k not in {"GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"}},
        **(extra or {}),
    }


def _git(root: Path | str, *args: str, env: dict[str, str] | None = None, data: bytes | None = None) -> bytes:
    proc = subprocess.run(["git", "-C", str(root), *args], input=data, capture_output=True, env=_env(env), check=False)
    if proc.returncode:
        raise UsageError(f"git {args[0]} failed: {proc.stderr.decode('utf-8', 'replace').strip()[:400]}")
    return proc.stdout


def _text(root: Path | str, *args: str, env: dict[str, str] | None = None) -> str:
    return _git(root, *args, env=env).decode("utf-8", "replace").strip()


def _shared(repo: Path) -> str:
    """The git folder that all worktrees of a repository share. It outlives the worktree a build ran in."""
    return _text(repo, "rev-parse", "--path-format=absolute", "--git-common-dir")


def _home() -> Path:
    root = Path(os.environ.get("VEXJOY_BUILD_DIR") or Path.home() / ".cache" / "vexjoy" / "builds")
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    return root


def _untracked(root: Path) -> list[str]:
    return [
        p
        for p in _git(root, "ls-files", "-o", "--exclude-standard", "-z").decode("utf-8", "surrogateescape").split("\0")
        if p
    ]


def _digest(path: Path) -> str:
    if path.is_symlink():
        return os.readlink(path)
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else ""


def _unchanged(root: Path, skip: dict[str, str]) -> list[str]:
    """The user's own untracked files that nobody touched since the start. A finished draft is work."""
    return [p for p, digest in dict(skip).items() if _digest(root / p) == digest]


def _snapshot(root: Path, parent: str | None, skip: list[str]) -> str:
    """Commit the work tree as it is now, without touching its index, branch, or files."""
    index = _home() / f".index-{secrets.token_hex(6)}"
    env = {"GIT_INDEX_FILE": str(index), **_WHO}
    try:
        _git(root, "read-tree", "HEAD", env=env)
        _git(root, "add", "-A", env=env)
        ours = sorted(
            set(skip) & set(_git(root, "ls-files", "-z", env=env).decode("utf-8", "surrogateescape").split("\0"))
        )
        if ours:
            data = "\0".join(ours).encode("utf-8", "surrogateescape")
            _git(root, "update-index", "--force-remove", "-z", "--stdin", env=env, data=data)
        tree = _text(root, "write-tree", env=env)
        return _text(root, "commit-tree", tree, "-p", parent or "HEAD", "-m", "snapshot", env=env)
    finally:
        with contextlib.suppress(OSError):
            index.unlink()


def _clone(source: Path, commit: str, dest: Path) -> None:
    """A separate clone: worktrees would share refs, so one builder could read the other's branch."""
    _git(source, "clone", "-q", "--shared", "--no-checkout", "--no-tags", str(source), str(dest))
    _git(dest, "remote", "remove", "origin")
    _git(dest, "checkout", "-q", "-B", "work", commit)
    shutil.rmtree(dest / ".git" / "logs", ignore_errors=True)


def _run_script(script: Path, repo: Path, timeout: int) -> tuple[int, str]:
    """Run a script with the repo as its argument and its directory. Return (exit code, output)."""
    runner = {".py": [sys.executable], ".sh": ["bash"], ".js": ["node"], ".mjs": ["node"]}.get(script.suffix, [])
    return _run([*runner, str(script), str(repo)], repo, timeout)


def _run(cmd: list[str] | str, cwd: Path, timeout: int) -> tuple[int, str]:
    try:
        proc = subprocess.run(
            cmd, cwd=cwd, shell=isinstance(cmd, str), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
            timeout=timeout, check=False, env=_env(), text=True, encoding="utf-8", errors="replace",
        )  # fmt: skip
    except subprocess.TimeoutExpired:
        return 124, f"timed out after {timeout}s"
    except OSError as exc:
        raise UsageError(f"cannot run {cmd!r}: {exc}") from exc
    return proc.returncode, proc.stdout[-4000:]


# --- state ---------------------------------------------------------------------------------------


def _save(state: dict[str, Any], event: str, **fields: Any) -> None:
    run = Path(state["dir"])
    tmp = run / "state.tmp"
    tmp.write_text(json.dumps(state, indent=2), encoding="utf-8")
    os.replace(tmp, run / "state.json")
    line = {"ts": datetime.now(timezone.utc).isoformat(), "run": run.name, "event": event, **fields}
    with (run / "events.jsonl").open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(line) + "\n")


def _find(key: str, repo: Path) -> dict[str, Any] | None:
    """The newest run of this key for this repo."""
    for path in sorted(_home().glob(f"{key}-*/state.json"), reverse=True):
        state = json.loads(path.read_text(encoding="utf-8"))
        if state["key"] == key and state["repo"] == str(repo):  # The pattern for `fix` also finds `fix-login`.
            return state
    return None


def _load(args: argparse.Namespace) -> dict[str, Any]:
    state = _find(args.key, args.repo)
    if state is None:
        raise UsageError(f"no build run for key {args.key} in {args.repo}: run `start` first")
    return state


def _locked(func: Callable[[argparse.Namespace], int]) -> Callable[[argparse.Namespace], int]:
    """One writer at a time: two commands that load the same state would each save it without the other's change."""

    def run(args: argparse.Namespace) -> int:
        with (Path(_load(args)["dir"]) / "lock").open("a+b") as handle:
            if fcntl:
                fcntl.flock(handle, fcntl.LOCK_EX)
            else:
                handle.seek(0)
                while True:
                    try:
                        msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
                        break
                    except OSError:  # It gives up after ten seconds.
                        continue
            return func(args)

    return run


def _accept_script(state: dict[str, Any]) -> Path:
    path = Path(state["accept"])
    if hashlib.sha256(path.read_bytes()).hexdigest() != state["accept_sha"]:
        raise UsageError("the acceptance script changed after start: start again")
    return path


def _open_blocks(state: dict[str, Any], cand: str) -> list[dict[str, Any]]:
    return [b for b in state["blocks"] if b["candidate"] == cand and b["status"] == "open"]


# --- start ---------------------------------------------------------------------------------------

BUILDER_PROMPT = """Read {brief} in full and complete it in the repository {repo} (branch `work`, checked out).

{skills}Work only inside that repository. Read and write nothing in the directories beside it. Do not start subagents.
Build the real thing: no stubs, no placeholders, no hard-coded results, and no edits that weaken existing tests.
Then use it the way its user would and read what it does. A report of success with no such run is a failure.
Stop every process you started. Commit locally. Do not push.

Report: the approach in at most five lines, the exact commands you ran with exit codes and test counts, and
each requirement you could not prove.
"""


def cmd_start(args: argparse.Namespace) -> int:
    brief, accept = Path(args.brief), Path(args.accept)
    for path in (brief, accept):
        if not path.is_file():
            raise UsageError(f"no such file: {path}")
    if args.since and args.mode != "review":
        raise UsageError("--since is for --mode review: work that already exists cannot be built blind")
    skip = [] if args.since else _untracked(args.repo)
    base = _text(args.repo, "rev-parse", f"{args.since}^{{commit}}") if args.since else _snapshot(args.repo, None, skip)
    run = _home() / f"{args.key}-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%f')}"
    run.mkdir(mode=0o700)
    hidden = run / f"accept{accept.suffix}"
    shutil.copy(accept, hidden)
    shutil.copy(brief, run / "brief.md")
    state: dict[str, Any] = {
        "dir": str(run), "key": args.key, "repo": str(args.repo), "mode": args.mode, "base": base,
        "shared": _shared(args.repo),
        "skip": {p: _digest(args.repo / p) for p in skip}, "reviewed": [],
        "accept": str(hidden), "accept_sha": hashlib.sha256(hidden.read_bytes()).hexdigest(), "suite": args.suite,
        "setup": args.setup, "test_edits": args.test_edits, "timeout": args.timeout, "status": "building", "round": 0,
        "candidates": {}, "blocks": [], "reviews": [],
    }  # fmt: skip

    control = _home() / f"c-{secrets.token_hex(4)}"
    try:
        _new_clone(state, control)
        code, output = _run_script(hidden, control, args.timeout)
    finally:
        shutil.rmtree(control, ignore_errors=True)
    state["base_output"] = output
    if code == 0:
        _save(state, "refused", reason="acceptance passes on the starting code")
        print("REFUSED: the acceptance script passes before any work, so it cannot show that something was built.")
        return 1
    if code in (124, 126, 127):
        print(f"REFUSED: the acceptance script did not run (exit {code}):\n{output}")
        return 1
    print(f"Acceptance fails on the starting code (exit {code}), as it must. Check that this is the reason you expect:")
    print("\n".join(output.splitlines()[-12:]))

    skills = f"Load these skills with the Skill tool first: {', '.join(args.skills)}.\n" if args.skills else ""
    for name in ("one", "two") if args.mode == "blind" else ("one",):
        if args.mode == "blind":
            work = _home() / f"w-{secrets.token_hex(4)}"
            work.mkdir(mode=0o700)
            _new_clone(state, work / args.repo.name)
            shutil.copy(brief, work / "TASK.md")
            repo = work / args.repo.name
            prompt = run / f"builder-{name}.txt"
            prompt.write_text(BUILDER_PROMPT.format(brief=work / "TASK.md", repo=repo, skills=skills), encoding="utf-8")
            print(f"BUILDER {name}: {prompt}")
        else:
            repo = args.repo
        state["candidates"][name] = {"repo": str(repo)}
    _save(state, "started", mode=args.mode, base_exit=code)
    if args.mode == "blind":
        print(
            "Give each file above to one fresh agent, as its whole prompt, each on a different model when this harness "
            "offers more than one. Never start another harness."
        )
        print("Never tell a builder about the other one or the acceptance script. When both finish, run `collect`.")
    else:
        print("Do the work in the repo, then run `collect`.")
    return 0


def _new_clone(state: dict[str, Any], dest: Path) -> None:
    _clone(Path(state["repo"]), state["base"], dest)
    if state["setup"]:
        code, output = _run(state["setup"], dest, state["timeout"])
        if code:
            raise UsageError(f"setup failed (exit {code}): {output[-400:]}")


# --- collect -------------------------------------------------------------------------------------

REVIEWER_PROMPT = """You are reviewing {count} of one task. You did not write {pronoun}. Assume it may be wrong or unfinished.

Task: {brief}
{listing}
In each repository `git diff HEAD~1` shows the change. For each one, use it the way its user would: run the real
path through it, then try to break every numbered requirement. Do not trust comments, test names, or passing tests.

You can block a version only with a bug you can reproduce. For each bug write one script into {out} that takes the
repository path as its argument, exits {bug} when the bug shows and 0 when it does not. Use .py or .sh. Run it first.
Style, naming, structure, and risks that you did not trigger do not count. No findings is a valid result.
Read nothing outside the paths named here. Do not change the repositories. Do not start subagents. Stop what you start.

Report for each bug: the version label, the script path, the requirement it breaks, and one plain sentence.
Then list what you ran for each version, with what you saw.
"""


def _weakened(state: dict[str, Any], repo: Path, commit: str) -> list[str]:
    """Existing tests that lost strength, judged by the graph runner's own rule."""
    guard = load_script_module(Path(__file__).resolve().parent / "graph-loop.py", "graph_loop")
    out = []
    changed = _git(repo, "diff", "--name-only", "--no-renames", "--diff-filter=MD", "-z", state["base"], commit)
    for path in filter(None, changed.decode("utf-8", "surrogateescape").split("\0")):
        if not guard._is_test(path) or guard._in_scope(path, state["test_edits"]):
            continue
        old = _git(repo, "show", f"{state['base']}:{path}").decode("utf-8", "replace")
        exists = _git(repo, "ls-tree", commit, "--", path)
        new = _git(repo, "show", f"{commit}:{path}").decode("utf-8", "replace") if exists else None
        why = guard._weakened_test(path, old, new)
        if why:
            out.append(f"{path}: {why}")
    return out


def _judge(state: dict[str, Any], name: str) -> dict[str, Any]:
    """Snapshot one version and run every check on a clean copy of it."""
    cand = state["candidates"][name]
    repo = Path(cand["repo"])
    if cand.get("review"):  # the copy of the round before
        shutil.rmtree(Path(cand["review"]).parent, ignore_errors=True)
    commit = _snapshot(repo, state["base"], _unchanged(repo, state["skip"]) if state["mode"] == "review" else [])
    stat = _text(repo, "diff", "--numstat", state["base"], commit).splitlines()
    lines = sum(int(n) for row in stat for n in row.split("\t")[:2] if n.isdigit())
    problems: list[str] = []
    label_dir = _home() / f"r-{secrets.token_hex(4)}"
    copy = label_dir / Path(state["repo"]).name
    if not stat:
        problems.append("NOT BUILT: nothing changed")
    else:
        label_dir.mkdir(mode=0o700)
        _review_copy(state, repo, commit, copy)
        code, output = _run_script(_accept_script(state), copy, state["timeout"])
        if code:
            problems.append(f"acceptance failed (exit {code}):\n{output[-1500:]}")
        if state["suite"]:
            code, output = _run(state["suite"], copy, state["timeout"])
            if code:
                problems.append(f"test suite failed (exit {code}):\n{output[-1500:]}")
        problems += [f"weakened test: {w}" for w in _weakened(state, repo, commit)]
        # Fixed bugs too: a later fix can bring one back.
        for block in [b for b in state["blocks"] if b["candidate"] == name and b["status"] in {"open", "fixed"}]:
            if _shows_bug(Path(block["repro"]), copy, state["timeout"])[0]:
                block["status"] = "open"
                problems.append(f"bug {block['id']} still shows: {block['claim']}")
            else:
                block["status"] = "fixed"
        _git(copy, "checkout", "-q", "--", ".")
    return {**cand, "commit": commit, "files": len(stat), "lines": lines, "problems": problems, "review": str(copy)}


def _review_copy(state: dict[str, Any], repo: Path, commit: str, dest: Path) -> None:
    """The starting code plus one unnamed commit. No remote, branch name, author, or builder commit survives."""
    ref = f"refs/heads/r{secrets.token_hex(4)}"
    _git(repo, "update-ref", ref, commit)
    try:
        url = Path(repo).resolve().as_uri()
        _git(repo, "clone", "-q", "--depth", "2", "--no-tags", "-b", ref.rsplit("/", 1)[1], url, str(dest))
    finally:
        _git(repo, "update-ref", "-d", ref)
    _git(dest, "remote", "remove", "origin")
    _git(dest, "checkout", "-q", "-B", "review")
    _git(dest, "branch", "-q", "-D", ref.rsplit("/", 1)[1])
    shutil.rmtree(dest / ".git" / "logs", ignore_errors=True)
    if state["setup"]:
        _run(state["setup"], dest, state["timeout"])


def cmd_collect(args: argparse.Namespace) -> int:
    state = _load(args)
    if state["status"] in {"shipped", "failed"}:
        raise UsageError(f"this run already {state['status']}: start a new one")
    if state["round"] > MAX_REVIEW_ROUNDS:
        raise UsageError("both rounds are used: run `verdict`")
    if state["round"] and not _round_done(state):
        raise UsageError(f"round {state['round']} is open: each reviewer needs `passed` first")
    for name in state["candidates"]:
        state["candidates"][name] = _judge(state, name)
    # A round in which no version passes gives the reviewers nothing to read, so it does not count.
    state["round"] += (
        any(not c["problems"] for c in state["candidates"].values()) or state["round"] == MAX_REVIEW_ROUNDS
    )
    final = state["round"] > MAX_REVIEW_ROUNDS
    names = list(state["candidates"])
    random.SystemRandom().shuffle(names)
    state["labels"] = dict(zip(("X", "Y"), names, strict=False))
    state["status"] = "judging" if final else "reviewing"
    for label, name in state["labels"].items():
        cand = state["candidates"][name]
        print(
            f"builder {name}: {cand['files']} files, {cand['lines']} lines, {'PASS' if not cand['problems'] else 'FAIL'}"
        )
        for problem in cand["problems"]:
            print("  " + problem.replace("\n", "\n    "))
        cand["label"] = label
    live = [label for label, name in state["labels"].items() if not state["candidates"][name]["problems"]]
    if not live and not final:
        state["status"] = "building"
    if not final:
        state["reviewed"] = sorted({*state["reviewed"], *(state["labels"][x] for x in live)})
    _save(state, "collected", round=state["round"], failed=[n for n in names if state["candidates"][n]["problems"]])
    if final:
        print("Both review rounds are used. Run `verdict`.")
    elif not live:
        print("No version passes, so there is nothing to review yet. Send each builder its own failures, not the")
        print("acceptance script, then `collect` again. To stop instead: `verdict --give-up`.")
    else:
        _write_reviewer_prompts(state, live)
        _save(state, "prompts_written", round=state["round"])
    return 0 if live else 1


def _write_reviewer_prompts(state: dict[str, Any], live: list[str]) -> None:
    run = Path(state["dir"])
    for number in range(1, REVIEWERS + 1):
        # The second reviewer reads them in the opposite order, so reading order favors no version.
        order = live if number % 2 else live[::-1]
        out = _home() / f"f-{secrets.token_hex(4)}"
        out.mkdir(mode=0o700)
        state.setdefault("desks", []).append(str(out))
        shutil.copy(run / "brief.md", out / "TASK.md")
        listing = "".join(f"Version {x}: {state['candidates'][state['labels'][x]]['review']}\n" for x in order)
        many = len(order) > 1
        prompt = run / f"reviewer-{number}-round-{state['round']}.txt"
        prompt.write_text(
            REVIEWER_PROMPT.format(
                count="two versions" if many else "one version", pronoun="them" if many else "it",
                brief=out / "TASK.md", listing=listing, out=out, bug=BUG_SHOWN,
            ),
            encoding="utf-8",
        )  # fmt: skip
        print(f"REVIEWER {number}: {prompt}")
    print(
        "Give each file above to one fresh agent that built nothing here, each on a different model when this harness "
        "offers more than one. Never start another harness. Then `block` each bug and `passed` each reviewer."
    )


# --- reviews -------------------------------------------------------------------------------------


def _shows_bug(script: Path, repo: Path, timeout: int) -> tuple[bool, str]:
    """True when the repro exits 42 in one of a few tries: a race does not show every time."""
    output = ""
    for _ in range(REPRO_TRIES):
        code, output = _run_script(script, repo, timeout)
        if code == BUG_SHOWN:
            return True, output
        output = f"exit {code}: {output[-600:]}"
    return False, output


def _round_done(state: dict[str, Any]) -> bool:
    return len({r["reviewer"] for r in state["reviews"] if r["round"] == state["round"]}) >= REVIEWERS


def _reviewing(args: argparse.Namespace) -> dict[str, Any]:
    state = _load(args)
    if state["status"] != "reviewing":
        raise UsageError(f"no review round is open (status: {state['status']})")
    return state


def cmd_block(args: argparse.Namespace) -> int:
    state = _reviewing(args)
    if args.label not in state["labels"]:
        raise UsageError(f"unknown label {args.label}: expected one of {', '.join(state['labels'])}")
    source = Path(args.repro)
    if not source.is_file():
        raise UsageError(f"no such repro: {source}")
    name = state["labels"][args.label]
    trial = Path(state["dir"]) / f"trial-{secrets.token_hex(6)}{source.suffix}"
    shutil.copy(source, trial)
    copy = Path(state["candidates"][name]["review"])
    args.shown, args.output = _shows_bug(trial, copy, args.timeout or state["timeout"])
    args.trial, args.copy = trial, copy
    return _locked(_record_block)(args)  # Only now: a repro can take minutes, and the other reviewer must not wait.


def _record_block(args: argparse.Namespace) -> int:
    state = _reviewing(args)
    name = state["labels"].get(args.label)
    if name is None or Path(state["candidates"][name]["review"]) != args.copy:
        args.trial.unlink()
        raise UsageError("the round changed while the repro ran: block it again on the new version")
    shown, output, number = args.shown, args.output, len(state["blocks"]) + 1
    repro = Path(state["dir"]) / f"repro-{number}{args.trial.suffix}"
    args.trial.replace(repro)
    state["blocks"].append(
        {
            "id": number, "round": state["round"], "reviewer": args.reviewer, "label": args.label, "candidate": name,
            "claim": args.claim, "requirement": args.requirement, "repro": str(repro),
            "status": "open" if shown else "dropped", "why": "" if shown else f"did not reproduce ({output[:300]})",
        }
    )  # fmt: skip
    _save(state, "block", id=number, reproduced=shown)
    print(
        f"bug {number} on {args.label}: {'REPRODUCED, blocks this version' if shown else 'DROPPED, did not reproduce'}"
    )
    print(output[-800:])
    return 0 if shown else 1


def cmd_drop(args: argparse.Namespace) -> int:
    state = _load(args)
    block = next((b for b in state["blocks"] if b["id"] == args.id and b["status"] == "open"), None)
    if block is None:
        raise UsageError(f"no open bug {args.id}")
    block.update(status="dropped", why=f"reproduced, set aside: {args.why}")
    cand = state["candidates"][block["candidate"]]
    cand["problems"] = [p for p in cand.get("problems", []) if not p.startswith(f"bug {args.id} still shows:")]
    _save(state, "drop", id=args.id, why=args.why)
    print(f"bug {args.id} set aside. The report shows it with your reason.")
    return 0


def cmd_passed(args: argparse.Namespace) -> int:
    state = _reviewing(args)
    if args.ran.strip().lower() == "none":
        raise UsageError("--ran says what the reviewer ran and saw: a review that ran nothing does not count")
    state["reviews"].append({"round": state["round"], "reviewer": args.reviewer, "model": args.model, "ran": args.ran})
    _save(state, "review_done", reviewer=args.reviewer, round=state["round"])
    if not _round_done(state):
        print("Recorded. Waiting for the other reviewer.")
        return 0
    failing = [n for n in state["candidates"] if _failing(state, n)]
    if not failing:
        print("Round complete. Every version passes. Run `verdict`.")
    else:
        for name in failing:
            print(f"builder {name} must fix:")
            for block in _open_blocks(state, name):
                print(f"  bug {block['id']}: {block['claim']} (repro: {block['repro']})")
            for problem in state["candidates"][name]["problems"]:
                print("  " + problem.splitlines()[0])
        print("Send each builder only its own list, then `collect`. Or run `verdict` now if another version passes.")
    return 0


# --- verdict and gate ----------------------------------------------------------------------------


def _failing(state: dict[str, Any], name: str) -> bool:
    unseen = name not in state["reviewed"]
    return bool(unseen or state["candidates"][name].get("problems") or _open_blocks(state, name))


def _report(state: dict[str, Any], winner: str | None) -> str:
    rows = [f"# Build report: {'shipped builder ' + winner if winner else 'NOTHING SHIPPED'}", ""]
    rows += ["| Builder | Files | Lines | Result |", "|---|---|---|---|"]
    for name, cand in state["candidates"].items():
        bugs = [f"bug {b['id']}" for b in _open_blocks(state, name)]
        unseen = [] if name in state["reviewed"] else ["no reviewer saw it"]
        why = "; ".join([p.splitlines()[0] for p in cand.get("problems", [])] + bugs + unseen)
        rows.append(f"| {name} | {cand.get('files', 0)} | {cand.get('lines', 0)} | {why or 'passes everything'} |")
    rows += ["", "## What the reviewers claimed", ""]
    if state["blocks"]:
        rows += ["| # | Round | Reviewer | Builder | Claim | Requirement | Outcome |", "|---|---|---|---|---|---|---|"]
        for b in state["blocks"]:
            outcome = " ".join(f"{b['status']} {b['why']}".split()).replace("|", "/")
            claim = b["claim"].replace("|", "/")
            rows.append(
                f"| {b['id']} | {b['round']} | {b['reviewer']} | {b['candidate']} | {claim} | {b['requirement']} | {outcome} |"
            )
    else:
        rows.append("No bugs claimed.")
    rows += ["", "## What the reviewers ran", ""]
    rows += [f"- Round {r['round']}, reviewer {r['reviewer']} ({r['model']}): {r['ran']}" for r in state["reviews"]]
    models = {r["model"].strip().lower() for r in state["reviews"]}
    if len(models) == 1:
        rows += ["", f"Every review ran on {state['reviews'][0]['model']}, so the reviewers can share blind spots."]
    return "\n".join(rows) + "\n"


def cmd_verdict(args: argparse.Namespace) -> int:
    state = _load(args)
    ready = {"judging": True, "reviewing": _round_done(state), "building": args.give_up}
    if not ready.get(state["status"]):
        raise UsageError(f"not ready (status: {state['status']}): collect, then get both reviews")
    good = [n for n in state["candidates"] if not _failing(state, n)]
    winner = min(good, key=lambda n: state["candidates"][n]["lines"]) if good else None
    if winner is None and state["round"] <= MAX_REVIEW_ROUNDS and not args.give_up:
        raise UsageError("no version passes yet and rounds remain: fix and `collect`, or pass --give-up")
    repo = Path(state["repo"])
    if winner and state["mode"] == "blind":
        cand = state["candidates"][winner]
        # The user's own diff settings could drop the prefixes that `apply` needs.
        plain = ("--binary", "--no-ext-diff", "--no-textconv", "--no-color", "--src-prefix=a/", "--dst-prefix=b/")
        patch = _git(cand["repo"], "diff", *plain, state["base"], cand["commit"])
        _git(repo, "apply", "--whitespace=nowarn", data=patch)
    state.update(status="shipped" if winner else "failed", winner=winner)
    if winner:
        cand = state["candidates"][winner]
        names = _git(cand["repo"], "diff", "--name-only", "-z", state["base"], cand["commit"])
        state["files"] = [n for n in names.decode("utf-8", "surrogateescape").split("\0") if n]
        state["shipped_at"] = int(time.time())
    report = Path(state["dir"]) / "report.md"
    report.write_text(_report(state, winner), encoding="utf-8")
    _save(state, "verdict", winner=winner, passing=good)
    print(report.read_text(encoding="utf-8"))
    print(f"Report: {report}")
    if not state.get("tokens"):
        print("Record each builder's and reviewer's token count: `tokens --who builder-one --count N`.")
    if winner and state["mode"] == "blind":
        print("The winning change is in the work tree, not committed.")
    return 0 if winner else 1


def cmd_verify(args: argparse.Namespace) -> int:
    state = _find(args.key, args.repo)
    if state is None or state["status"] != "shipped":
        why = "no build run was started" if state is None else f"the build run is '{state['status']}', not shipped"
        print(f"NOT PROVEN: {why} (key {args.key}). A report that the work is done does not pass this gate.")
        return 1
    code, output = _run_script(_accept_script(state), args.repo, state["timeout"])
    if code:
        print(f"NOT PROVEN: the acceptance script fails in the real tree (exit {code}):\n{output[-2000:]}")
        return 1
    cand = state["candidates"][state["winner"]]
    now = _snapshot(args.repo, state["base"], _unchanged(args.repo, state["skip"]))
    source = Path(cand["repo"])
    seen, here = _tree(source, cand["commit"]), _tree(args.repo, now)
    edited = sorted(p for p in seen.keys() | here.keys() if seen.get(p) != here.get(p))
    print(
        f"PROVEN: builder {state['winner']} shipped after {len(state['reviews'])} blind reviews; acceptance passes here."
    )
    if edited:
        more = f", and {len(edited) - 20} more" if len(edited) > 20 else ""
        print(f"Changed after review, so tell the user: {', '.join(edited[:20])}{more}")
    return 0


def _tree(repo: Path, commit: str) -> dict[str, str]:
    """Every file in *commit*: path to mode and content id."""
    rows = _git(repo, "ls-tree", "-r", "-z", "--full-tree", commit).decode("utf-8", "surrogateescape").split("\0")
    return {path: entry for entry, _, path in (row.partition("\t") for row in rows if row)}


def cmd_status(args: argparse.Namespace) -> int:
    state = _load(args)
    keep = ("dir", "mode", "status", "round", "winner")
    out = {k: state.get(k) for k in keep}
    out["open_bugs"] = [b["id"] for b in state["blocks"] if b["status"] == "open"]
    print(json.dumps(out, indent=2))
    return 0


def cmd_tokens(args: argparse.Namespace) -> int:
    if args.count <= 0:
        raise UsageError("--count is the number of tokens that the agent used")
    state = _load(args)
    tokens = state.setdefault("tokens", {})
    tokens[args.who] = tokens.get(args.who, 0) + args.count
    _save(state, "tokens", who=args.who, count=args.count)
    print(f"{args.who}: {tokens[args.who]:,} tokens, {sum(tokens.values()):,} for this build")
    return 0


def cmd_log(args: argparse.Namespace) -> int:
    """A later fix is a commit whose subject starts with "fix" or "revert" and that touches a file of the build."""
    shared = _shared(args.repo)
    print("| Build | Shipped | Tokens | Bugs caught before landing | Later fixes |\n|---|---|---|---|---|")
    for path in sorted(_home().glob("*/state.json")):
        state = json.loads(path.read_text(encoding="utf-8"))
        if state.get("shared") != shared or not state.get("shipped_at"):
            continue
        since = f"--since={state['shipped_at']}"
        rows = _text(args.repo, "log", "--reverse", since, "--format=%s", "--", *state["files"]).splitlines()
        # The oldest commit is the build itself.
        fixes = sum(row.lower().startswith(("fix", "revert")) for row in rows[1:])
        # Fixed, or left open in the version that lost. Two reviewers who report one broken requirement caught one bug.
        caught = len({(b["candidate"], b["requirement"]) for b in state["blocks"] if b["status"] in {"fixed", "open"}})
        tokens = sum(state.get("tokens", {}).values())
        day = datetime.fromtimestamp(state["shipped_at"], timezone.utc).date()
        print(f"| {state['key']} | {day} | {f'{tokens:,}' if tokens else 'not recorded'} | {caught} | {fixes} |")
    return 0


def cmd_clean(args: argparse.Namespace) -> int:
    """Delete this run's clones. A shipped run keeps what `verify` reads."""
    state = _load(args)
    keep = state.get("winner")
    gone = 0
    for desk in state.get("desks", []):  # accepted repros have their own copy in the run's folder
        shutil.rmtree(desk, ignore_errors=True)
    for name, cand in state["candidates"].items():
        doomed = [Path(cand["review"]).parent] if cand.get("review") else []
        if state["mode"] == "blind" and name != keep:
            doomed.append(Path(cand["repo"]).parent)
        for path in doomed:
            if path.parent == _home() and path.is_dir():
                shutil.rmtree(path, ignore_errors=True)
                gone += 1
    _save(state, "cleaned", removed=gone)
    print(f"removed {gone} clones; report and state stay in {state['dir']}")
    return 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    def add(name: str, func: Any, text: str, keyed: bool = True) -> argparse.ArgumentParser:
        cmd = sub.add_parser(name, help=text)
        if keyed:
            cmd.add_argument("--key", required=True, help="the key that build-dispatch.py printed, or any short name")
        cmd.add_argument("--repo", default=".", help="the repository (default: the current one)")
        cmd.set_defaults(func=func)
        return cmd

    p = add("start", cmd_start, "freeze the brief and the hidden check, make the builder clones")
    p.add_argument("--brief", required=True, help="the task, with numbered requirements")
    p.add_argument(
        "--accept", required=True, help="hidden script: takes the repo path, exits 0 only when the work is real"
    )
    p.add_argument("--mode", choices=("blind", "review"), default="blind")
    p.add_argument("--since", help="with --mode review: the commit from before work that is already in the tree")
    p.add_argument("--suite", help="the repo's own test command, run on every version")
    p.add_argument("--setup", help="command that prepares a fresh clone (generated files, dependencies)")
    p.add_argument("--skills", nargs="*", default=[], help="skills each builder loads")
    p.add_argument("--test-edits", nargs="*", default=[], help="existing tests the task must change")
    p.add_argument("--timeout", type=int, default=TIMEOUT_S)
    add("collect", _locked(cmd_collect), "check what was really built and make the review copies")
    p = add("block", cmd_block, "test a reviewer's bug")
    p.add_argument("--label", required=True, choices=("X", "Y"))
    p.add_argument("--reviewer", type=int, required=True, choices=range(1, REVIEWERS + 1))
    p.add_argument("--claim", required=True)
    p.add_argument("--requirement", required=True, help="the requirement in the brief that it breaks")
    p.add_argument("--repro", required=True)
    p.add_argument("--timeout", type=int)
    p = add("drop", _locked(cmd_drop), "set aside a reproduced bug that breaks no requirement")
    p.add_argument("--id", type=int, required=True)
    p.add_argument("--why", required=True)
    p = add("passed", _locked(cmd_passed), "record that a reviewer finished this round")
    p.add_argument("--reviewer", type=int, required=True, choices=range(1, REVIEWERS + 1))
    p.add_argument("--model", required=True)
    p.add_argument("--ran", required=True, help="what the reviewer ran and saw")
    p = add("verdict", _locked(cmd_verdict), "pick, apply, and report")
    p.add_argument("--give-up", action="store_true", help="end the run with nothing shipped")
    add("verify", cmd_verify, "the gate")
    add("status", cmd_status, "show the run")
    p = add("tokens", _locked(cmd_tokens), "record what one agent used")
    p.add_argument("--who", required=True, help="for example builder-one or reviewer-2-round-1")
    p.add_argument("--count", type=int, required=True)
    add("log", cmd_log, "what each build cost, caught, and still needed fixed later", keyed=False)
    add("clean", cmd_clean, "delete the clones")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    started = time.monotonic()
    try:
        args.repo = Path(_text(args.repo, "rev-parse", "--show-toplevel")).resolve()
        return args.func(args)
    except UsageError as exc:
        print(f"blind-build: {exc}", file=sys.stderr)
        return 2
    finally:
        if time.monotonic() - started > 60:  # planted-bug: ok - prints how long a slow step took
            print(f"blind-build {args.command}: {time.monotonic() - started:.0f}s", file=sys.stderr)


if __name__ == "__main__":
    sys.exit(main())
