"""merge-queue.py: driven through its CLI against temporary origins, with a fake `gh` on PATH."""

from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lib.script_loader import load_script_module

if sys.platform == "win32":
    pytest.skip("the queue needs fcntl; it runs on Linux and macOS", allow_module_level=True)

SCRIPT = Path(__file__).resolve().parents[1] / "merge-queue.py"
COUNT = r"(\d+) passed"

# Answers check-runs from a JSON rule file, and proves which commits the origin's queue branches held.
FAKE_GH = r"""#!{python}
import json, os, re, subprocess, sys
from pathlib import Path
home = Path({home!r})
sha, page = re.fullmatch(r"repos/o/n/commits/([0-9a-f]{{40}})/check-runs\?per_page=100(?:&page=(\d+))?", sys.argv[2]).groups()
refs = subprocess.run(["git", "-C", {origin!r}, "for-each-ref", "--format=%(objectname) %(refname)", "refs/heads/queue"],
                      capture_output=True, text=True).stdout
rule = (home / "rule.py").read_text()
if not refs and "refs" not in rule:  # what GitHub says about a commit that nobody pushed
    sys.exit(f"gh: No commit found for SHA: {{sha}} (HTTP 422)")
with (home / "gh.log").open("a") as log:
    log.write(json.dumps({{"argv": sys.argv[1:], "sha": sha, "refs": refs}}) + "\n")
polls = len((home / "gh.log").read_text().splitlines())
exec(rule)
"""


class World:
    """One origin, one user checkout, one queue directory."""

    def __init__(self, tmp: Path) -> None:
        self.tmp = tmp
        self.origin = tmp / "origin.git"
        self.user = tmp / "user"
        self.queue = tmp / "queue"
        self.bin = tmp / "bin"
        self.bin.mkdir()
        self.started: subprocess.Popen[bytes] | None = None
        self.env = {
            **{k: v for k, v in os.environ.items() if not k.startswith("GIT_")},
            "VEXJOY_QUEUE_DIR": str(self.queue),
            "VEXJOY_QUEUE_POLL_S": "0.05",
            "PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_SYSTEM": os.devnull,
            "GIT_AUTHOR_NAME": "Ann Author",
            "GIT_AUTHOR_EMAIL": "ann@example.com",
            "GIT_COMMITTER_NAME": "Cam Committer",
            "GIT_COMMITTER_EMAIL": "cam@example.com",
        }
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.origin)], check=True, env=self.env)
        subprocess.run(["git", "init", "-q", "-b", "main", str(self.user)], check=True, env=self.env)
        self.git("remote", "add", "origin", str(self.origin))

    def git(self, *args: str, cwd: Path | None = None) -> str:
        res = subprocess.run(["git", *args], cwd=cwd or self.user, env=self.env, capture_output=True, text=True)
        assert res.returncode == 0, res.stderr
        return res.stdout.strip()

    def write(self, files: dict[str, str]) -> None:
        for name, text in files.items():
            path = self.user / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)

    def commit(self, message: str, files: dict[str, str]) -> str:
        self.write(files)
        self.git("add", "-A")
        self.git("commit", "-q", "-m", message)
        return self.git("rev-parse", "HEAD")

    def config(self, command: str, core: tuple[str, ...] = (), timeout_s: float = 60, **over: Any) -> str:
        gate = {"type": "command", "command": command, "count_pattern": COUNT}
        return json.dumps({"branch": "main", "core": list(core), "timeout_s": timeout_s, "gate": gate, **over})

    def seed(self, config: str | None, **files: str) -> None:
        base = {"base.txt": "base\n", **files}
        if config is not None:
            base[".vexjoy-queue.json"] = config
        self.commit("seeded the base", base)
        self.git("push", "-q", "origin", "main")

    def branch(self, name: str, files: dict[str, str], start: str = "main") -> str:
        self.git("checkout", "-q", "-b", name, start)
        sha = self.commit(f"added {name}", files)
        self.git("checkout", "-q", "main")
        return sha

    def cli(self, *args: str, **env: str) -> subprocess.CompletedProcess[str]:
        cmd = [sys.executable, str(SCRIPT), args[0], "--repo", str(self.user), *args[1:]]
        return subprocess.run(cmd, env={**self.env, **env}, capture_output=True, text=True, timeout=120)

    def submit(self, ref: str, *flags: str) -> str:
        res = self.cli("submit", "--ref", ref, *flags)
        assert res.returncode == 0, res.stderr
        assert re.fullmatch(r"\S+\n", res.stdout)
        return res.stdout.strip()

    def run(self, code: int) -> subprocess.CompletedProcess[str]:
        res = self.cli("run")
        assert res.returncode == code, res.stdout + res.stderr
        return res

    def start(self) -> subprocess.Popen[bytes]:
        cmd = [sys.executable, str(SCRIPT), "run", "--repo", str(self.user)]
        self.started = subprocess.Popen(cmd, env=self.env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return self.started

    def status(self) -> list[dict[str, Any]]:
        res = self.cli("status")
        assert res.returncode == 0, res.stderr
        return json.loads(res.stdout)["entries"]

    def states(self) -> list[str]:
        return [e["state"] for e in self.status()]

    def events(self) -> list[dict[str, Any]]:
        (path,) = self.queue.glob("*/events.jsonl")
        return [json.loads(line) for line in path.read_text().splitlines()]

    def tip(self) -> str:
        return self.git("rev-parse", "main", cwd=self.origin)

    def subjects(self) -> list[str]:
        """Subjects on origin main after the seed, oldest first. Fails on a merge commit."""
        assert self.git("rev-list", "--merges", "main", cwd=self.origin) == ""
        return self.git("log", "--reverse", "--format=%s", "main", cwd=self.origin).splitlines()[1:]

    def gated(self) -> list[str]:
        """Which feature files each gate run saw, from a gate that starts with LOG."""
        return (self.tmp / "gate.log").read_text().splitlines()

    def log_gate(self, check: str = "") -> str:
        return f"echo $(ls | grep -v base) >> '{self.tmp}/gate.log'; {check or 'true'} && echo 3 passed"


@pytest.fixture
def world(tmp_path: Path) -> Iterator[World]:
    made = World(tmp_path)
    yield made
    if made.started and made.started.poll() is None:  # a test that failed half way
        made.started.kill()
        made.started.wait()


def wait_for(what: Callable[[], object]) -> None:
    deadline = time.monotonic() + 30
    while not what():
        assert time.monotonic() < deadline, "timed out waiting"
        time.sleep(0.02)


def alive(pid: int) -> bool:
    try:
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] not in "ZX"
    except (FileNotFoundError, ProcessLookupError):
        if Path("/proc").is_dir():
            return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


# --- submit ------------------------------------------------------------------


def test_submit_pins_the_commit(world: World) -> None:
    world.seed(world.config("echo 1 passed"))
    sha = world.branch("a", {"a": "1"})
    entry = world.submit("a")
    world.git("branch", "-f", "a", "main")
    world.git("branch", "-D", "a")
    assert world.status() == [{"id": entry, "sha": sha, "state": "queued", "reason": None, "landed_as": []}]
    world.run(0)
    assert world.subjects() == ["added a"]
    assert world.status()[0]["landed_as"] == [world.tip()]


def test_submit_refuses_what_adds_nothing(world: World) -> None:
    world.seed(world.config("echo 1 passed"))
    for name in "ba":  # a lands behind b, so its landed copy is another commit
        world.branch(name, {name: "1"})
        world.submit(name)
    world.run(0)
    assert world.status()[1]["landed_as"] != [world.status()[1]["sha"]]
    for ref in ("main", "a", "no-such-ref", "--all"):
        res = world.cli("submit", f"--ref={ref}")
        assert (res.returncode, res.stdout) == (2, ""), ref
    assert len(world.status()) == 2


def test_submit_reads_head_of_a_linked_worktree(world: World) -> None:
    world.seed(world.config("echo 1 passed"))
    sha = world.branch("a", {"a": "1"})
    linked = world.tmp / "linked"
    world.git("worktree", "add", "-q", "--detach", str(linked), "a")
    cmd = [sys.executable, str(SCRIPT), "submit", "--repo", str(linked), "--ref", "HEAD"]
    subprocess.run(cmd, env=world.env, check=True, capture_output=True)
    assert world.status()[0]["sha"] == sha


def test_concurrent_submits_all_queue(world: World) -> None:
    world.seed(world.config("echo 1 passed"))
    shas = {world.branch(f"b{i}", {f"b{i}": "1"}) for i in range(5)}
    cmd = [sys.executable, str(SCRIPT), "submit", "--repo", str(world.user), "--ref"]
    procs = [subprocess.Popen([*cmd, f"b{i}"], env=world.env, stdout=subprocess.PIPE, text=True) for i in range(5)]
    ids = [p.communicate(timeout=60)[0].strip() for p in procs]
    assert [p.returncode for p in procs] == [0] * 5
    assert len(set(ids)) == 5
    assert {e["sha"] for e in world.status()} == shas


# --- order, batches, history -------------------------------------------------


def test_batches_of_three_in_submit_order(world: World) -> None:
    world.seed(world.config(world.log_gate()))
    for name in "dcba":
        world.branch(name, {name: "1"})
        world.submit(name)
    world.run(0)
    assert world.subjects() == ["added d", "added c", "added b", "added a"]
    assert world.gated() == ["b c d", "a b c d"]
    landed = [sha for e in world.status() for sha in e["landed_as"]]
    assert landed == world.git("rev-list", "--reverse", "main", cwd=world.origin).splitlines()[1:]


def test_core_entries_go_alone(world: World) -> None:
    world.seed(world.config(world.log_gate(), core=("hooks/*",)))
    for name, files in (("a", {"a": "1"}), ("b", {"hooks/x/b.py": "1"}), ("c", {"c": "1"}), ("d", {"d": "1"})):
        world.branch(name, files)
        world.submit(name, *(["--core"] if name == "c" else []))
    world.run(0)
    assert world.gated() == ["a", "a hooks", "a c hooks", "a c d hooks"]


def test_moving_a_core_file_away_is_core(world: World) -> None:
    world.seed(world.config(world.log_gate(), core=("guard",)), guard="long enough to be seen as a rename\n" * 5)
    world.branch("a", {"a": "1"})
    world.git("checkout", "-q", "-b", "b")
    world.git("mv", "guard", "z")
    world.git("commit", "-q", "-m", "moved guard")
    world.git("checkout", "-q", "main")
    world.submit("a")
    world.submit("b")
    world.run(0)
    assert world.gated() == ["a guard", "a z"]


def test_history_is_linear_and_keeps_author_and_message(world: World) -> None:
    world.seed(world.config("echo 1 passed"))
    world.git("checkout", "-q", "-b", "side")
    world.commit("side work", {"side": "1"})
    world.git("checkout", "-q", "-b", "a", "main")
    message = "main work\n\n# not a comment\n  body: é\n\nTrailer: yes"
    world.env.update(GIT_AUTHOR_NAME="Zoë", GIT_AUTHOR_DATE="2001-02-03T04:05:06+0700")
    world.commit(message, {"a": "1"})
    world.git("merge", "-q", "--no-ff", "-m", "merged side", "side")
    world.git("checkout", "-q", "main")
    world.commit("moved main", {"moved": "1"})
    world.git("push", "-q", "origin", "main")
    world.submit("a")
    world.run(0)
    assert world.subjects()[0] == "moved main"
    assert sorted(world.subjects()[1:]) == ["main work", "side work"]
    shas = world.status()[0]["landed_as"]
    shown = [world.git("show", "-s", "--format=%an|%aI|%B", s, cwd=world.origin) for s in shas]
    assert f"Zoë|2001-02-03T04:05:06+07:00|{message}" in shown


def test_merge_with_its_own_changes_bounces_instead_of_losing_them(world: World) -> None:
    world.seed(world.config("echo 1 passed"))
    world.branch("side", {"side": "1"})
    world.git("checkout", "-q", "-b", "a")
    world.commit("work", {"a": "1"})
    world.git("merge", "-q", "--no-commit", "--no-ff", "side")
    world.commit("merged side", {"extra": "only in the merge"})
    world.git("checkout", "-q", "main")
    world.submit("a")
    world.run(1)
    assert "changes of its own" in world.status()[0]["reason"]
    assert world.subjects() == []


def union_world(world: World) -> None:
    """A base whose CHANGELOG merges by union, with git's init.defaultBranch unset as in every test here."""
    world.seed(world.config("echo 1 passed"), **{".gitattributes": "CHANGELOG merge=union\n", "CHANGELOG": "start\n"})


def test_automatic_union_merge_is_not_a_change_of_its_own(world: World) -> None:
    union_world(world)
    world.branch("side", {"CHANGELOG": "start\nside\n"})
    world.git("checkout", "-q", "-b", "a")
    world.commit("added a", {"CHANGELOG": "start\na\n"})
    world.git("merge", "-q", "--no-ff", "-m", "merged side", "side")
    world.git("checkout", "-q", "main")
    world.submit("a")
    world.run(0)
    assert sorted(world.subjects()) == ["added a", "added side"]
    assert sorted(world.git("show", "main:CHANGELOG", cwd=world.origin).split()) == ["a", "side", "start"]


def test_union_appends_do_not_conflict(world: World) -> None:
    union_world(world)
    for name in "ab":
        world.branch(name, {"CHANGELOG": f"start\n{name}\n"})
        world.submit(name)
    world.run(0)
    assert world.subjects() == ["added a", "added b"]
    assert world.git("show", "main:CHANGELOG", cwd=world.origin).split() == ["start", "a", "b"]


def test_landed_union_line_that_was_built_upon_does_not_land_again(world: World) -> None:
    union_world(world)
    world.branch("a", {"CHANGELOG": "one\n"})
    world.branch("b", {"b": "1"}, start="a")
    move_main(world)
    world.submit("a")
    world.run(0)
    move_main(world, "built on a", {"CHANGELOG": "two\n"})
    world.submit("b")
    world.run(0)
    assert world.subjects() == ["moved main", "added a", "built on a", "added b"]
    assert world.git("show", "main:CHANGELOG", cwd=world.origin) == "two"


def test_conflict_bounces_alone(world: World) -> None:
    world.seed(world.config("echo 1 passed"))
    for name, files in (("a", {"base.txt": "a\n"}), ("b", {"base.txt": "b\n"}), ("c", {"c": "1"})):
        world.branch(name, files)
        world.submit(name)
    world.run(1)
    assert world.states() == ["landed", "bounced", "landed"]
    assert "conflicts in base.txt" in world.status()[1]["reason"]
    assert world.subjects() == ["added a", "added c"]


def test_conflict_with_an_entry_that_bounces_is_forgiven(world: World) -> None:
    world.seed(world.config("! grep bad base.txt && echo 1 passed"))
    world.branch("a", {"base.txt": "bad\n"})
    world.branch("b", {"base.txt": "good\n"})
    world.submit("a")
    world.submit("b")
    world.run(1)
    assert world.states() == ["bounced", "landed"]


def test_stacked_and_repeated_entries_land_once(world: World) -> None:
    world.seed(world.config("echo 1 passed"))
    world.branch("a", {"a": "1"})
    world.branch("b", {"b": "1"}, start="a")
    for ref in ("a", "b", "a"):
        world.submit(ref)
    world.run(1)
    assert world.subjects() == ["added a", "added b"]
    assert world.states() == ["landed", "landed", "bounced"]
    assert "adds nothing" in world.status()[2]["reason"]


# --- entries that share commits with what already landed ----------------------


def edits(world: World, name: str, *texts: str, start: str = "main") -> None:
    """A branch with one commit per text, all on the same line of base.txt."""
    world.git("checkout", "-q", "-b", name, start)
    for i, text in enumerate(texts):
        world.commit(f"{name} {i}", {"base.txt": text})
    world.git("checkout", "-q", "main")


def move_main(world: World, message: str = "moved main", files: dict[str, str] | None = None) -> None:
    """Commit on origin main itself, so that what lands next is a copy."""
    world.git("fetch", "-q", "origin")
    world.git("checkout", "-q", "-B", "direct", "origin/main")
    world.commit(message, files or {"moved": "1"})
    world.git("push", "-q", "origin", "direct:main")
    world.git("checkout", "-q", "main")


def base_txt(world: World) -> str:
    return world.git("show", "main:base.txt", cwd=world.origin)


@pytest.mark.parametrize("together", [True, False])
def test_entry_stacked_on_a_landed_copy_lands(world: World, together: bool) -> None:
    world.seed(world.config("echo 1 passed"))
    edits(world, "a", "1\n", "2\n")
    world.branch("b", {"b": "1"}, start="a")
    move_main(world)
    world.submit("a")
    if not together:
        world.run(0)
        move_main(world, "built on a", {"base.txt": "3\n"})
    world.submit("b")
    res = world.run(0)
    extra = [] if together else ["built on a"]
    assert world.subjects() == ["moved main", "a 0", "a 1", *extra, "added b"]
    assert "already there" in res.stdout
    assert len(world.events()[-1]["already_there"]) == 2


def test_landed_commits_that_cancel_out_do_not_land_again(world: World) -> None:
    world.seed(world.config("echo 1 passed"))
    edits(world, "a", "1\n", "base\n")
    world.git("checkout", "-q", "a")
    world.commit("a 2", {"a": "1"})
    world.branch("b", {"b": "1"}, start="a")
    move_main(world)
    world.submit("a")
    world.submit("b")
    world.run(0)
    assert world.subjects() == ["moved main", "a 0", "a 1", "a 2", "added b"]


@pytest.mark.parametrize("by_queue", [True, False])
def test_submit_refuses_landed_edits_of_one_line(world: World, by_queue: bool) -> None:
    world.seed(world.config("echo 1 passed"))
    edits(world, "a", "1\n", "2\n")
    move_main(world, files=None if by_queue else {"base.txt": "2\n"})
    if by_queue:
        world.submit("a")
        world.run(0)
    res = world.cli("submit", "--ref", "a")
    assert res.returncode == 2
    assert "adds nothing" in res.stderr


def test_reverted_branch_lands_again_whole(world: World) -> None:
    world.seed(world.config("echo 1 passed"))
    edits(world, "a", "1\n", "2\n")
    move_main(world)
    world.submit("a")
    world.run(0)
    move_main(world, "reverted a", {"base.txt": "base\n"})
    world.submit("a")
    world.run(0)
    assert world.subjects() == ["moved main", "a 0", "a 1", "reverted a", "a 0", "a 1"]
    assert base_txt(world) == "2"
    assert world.cli("submit", "--ref", "a").returncode == 2  # the second landing counts


def test_partly_reverted_branch_lands_only_the_reverted_commit(world: World) -> None:
    world.seed(world.config("echo 1 passed"))
    edits(world, "a", "1\n", "2\n")
    move_main(world)
    world.submit("a")
    world.run(0)
    move_main(world, "reverted a 1", {"base.txt": "1\n"})
    world.submit("a")
    world.run(0)
    assert world.subjects()[-2:] == ["reverted a 1", "a 1"]
    assert base_txt(world) == "2"


def test_reverted_then_edited_change_bounces_and_is_not_skipped(world: World) -> None:
    world.seed(world.config("echo 1 passed"))
    edits(world, "a", "1\n", "2\n")
    world.branch("b", {"b": "1"}, start="a")
    move_main(world)
    world.submit("a")
    world.run(0)
    move_main(world, "reverted a", {"base.txt": "base\n"})
    move_main(world, "edited the line", {"base.txt": "9\n"})
    world.submit("b")
    world.run(1)
    assert "conflicts in base.txt" in world.status()[1]["reason"]


def test_empty_commit_is_kept(world: World) -> None:
    world.seed(world.config("echo 1 passed"))
    world.git("checkout", "-q", "-b", "a")
    world.commit("first", {"a": "1"})
    world.git("commit", "-q", "--allow-empty", "-m", "marker")
    world.commit("last", {"a": "2"})
    world.git("checkout", "-q", "main")
    move_main(world)
    world.submit("a")
    world.run(0)
    assert world.subjects() == ["moved main", "first", "marker", "last"]
    assert len(world.status()[0]["landed_as"]) == 3
    assert world.cli("submit", "--ref", "a").returncode == 2


# --- failing gates -----------------------------------------------------------


@pytest.mark.parametrize("bad", ["a", "b", "c"])
def test_bisect_bounces_only_the_faulty_entry(world: World, bad: str) -> None:
    world.seed(world.config(f"test ! -e {bad} || {{ echo the {bad} check broke; exit 3; }} && echo 1 passed"))
    for name in "abc":
        world.branch(name, {name: "1"})
        world.submit(name)
    world.run(1)
    for name, entry in zip("abc", world.status()):
        assert entry["state"] == ("bounced" if name == bad else "landed")
        if name == bad:
            assert f"the {bad} check broke" in entry["reason"]
    assert world.subjects() == [f"added {n}" for n in "abc" if n != bad]


def test_entries_that_fail_only_together(world: World) -> None:
    world.seed(world.config("! { test -e a && test -e c; } && echo 1 passed"))
    for name in "abc":
        world.branch(name, {name: "1"})
        world.submit(name)
    world.run(1)
    assert world.states() == ["landed", "landed", "bounced"]


def test_broken_branch_bounces_nothing(world: World) -> None:
    world.seed(world.config("echo always red; exit 1"))
    for name in "ab":
        world.branch(name, {name: "1"})
        world.submit(name)
    before = world.tip()
    res = world.run(1)
    assert "main is broken" in res.stderr
    assert world.states() == ["queued", "queued"]
    assert world.tip() == before


def test_the_entry_that_mends_a_broken_branch_lands_from_behind(world: World) -> None:
    """Also when a core entry, and one that builds on it, are in front."""
    world.seed(world.config("test ! -f bad && echo 1 passed", core=("core*",)), bad="1")
    world.branch("a", {"core1": "1"})
    world.branch("b", {"b": "1"}, start="a")
    world.git("checkout", "-q", "-b", "mend", "main")
    world.git("rm", "-q", "bad")
    world.git("commit", "-qm", "added the fix")
    world.git("checkout", "-q", "main")
    for name in ("a", "b", "mend"):
        world.submit(name)
    world.run(0)
    assert world.subjects() == ["added the fix", "added a", "added b"]


@pytest.mark.parametrize("output", ["0 passed", "all good", "no tests ran"])
def test_a_pass_without_a_count_does_not_land(world: World, output: str) -> None:
    world.seed(world.config(f"test -e a && echo '{output}' || echo 1 passed"))
    world.branch("a", {"a": "1"})
    world.submit("a")
    world.run(1)
    assert output in world.status()[0]["reason"]
    assert world.subjects() == []


def test_gate_that_cannot_start_bounces_nothing(world: World) -> None:
    world.seed(world.config("no-such-gate-command"))
    world.branch("a", {"a": "1"})
    world.submit("a")
    assert "could not start" in world.run(1).stderr
    assert world.states() == ["queued"]
    assert world.subjects() == []


@pytest.mark.parametrize("gate", ["exit 127", "sleep 60"])
def test_an_entry_that_silences_the_gate_bounces_and_the_clean_ones_land(world: World, gate: str) -> None:
    world.seed(world.config("sh gate.sh", timeout_s=2), **{"gate.sh": "echo 1 passed\n"})
    world.branch("a", {"gate.sh": gate + "\n"})
    world.branch("b", {"b": "1"})
    world.submit("a")
    world.submit("b")
    world.run(1)
    assert world.states() == ["bounced", "landed"]
    assert world.subjects() == ["added b"]


def test_a_silent_gate_is_asked_about_the_target_once(world: World) -> None:
    """An outage must not cost one timeout per split of the batch."""
    world.seed(world.config("no-such-gate-command"))
    for name in "abc":
        world.branch(name, {name: "1"})
        world.submit(name)
    world.run(1)
    assert [e["event"] for e in world.events()].count("gate_silent") == 2
    assert world.states() == ["queued"] * 3


PLAIN = "import os, sys; os.execvp(sys.argv[1], sys.argv[1:])"
OWN_GROUP = "import os, sys; os.setpgid(0, 0); os.execvp(sys.argv[1], sys.argv[1:])"
OWN_SESSION = "import os, sys; os.setsid(); os.execvp(sys.argv[1], sys.argv[1:])"
DAEMON = "import os, sys; os.fork() and os._exit(0); os.setsid(); os.fork() and os._exit(0); os.execvp(sys.argv[1], sys.argv[1:])"


@pytest.mark.parametrize("escape", [PLAIN, OWN_GROUP, OWN_SESSION, DAEMON])
@pytest.mark.parametrize("ends", ["wait; sleep 300", "exit 1"])
def test_no_gate_child_outlives_the_gate(world: World, escape: str, ends: str) -> None:
    if escape == DAEMON and sys.platform != "linux":
        pytest.skip("only Linux can adopt a daemon")
    pidfile = world.tmp / "pid"
    child = world.tmp / "child.py"
    child.write_text(escape)
    start = f"'{sys.executable}' '{child}' sh -c 'echo $$ > {pidfile}; exec sleep 300' & "
    world.seed(world.config(f"{start} while ! test -s '{pidfile}'; do sleep 0.05; done; {ends}", timeout_s=3))
    world.branch("a", {"a": "1"})
    world.submit("a")
    assert ("timed out" if "wait" in ends else "main is broken") in world.run(1).stderr
    assert not alive(int(pidfile.read_text()))
    assert world.states() == ["queued"]
    assert world.subjects() == []


# --- config ------------------------------------------------------------------

GOOD_GATE = {"type": "command", "command": "true", "count_pattern": COUNT}


@pytest.mark.parametrize(
    "config",
    [
        None,
        "{",
        "[]",
        json.dumps({"branch": "main"}),
        json.dumps({"gate": GOOD_GATE}),
        json.dumps({"branch": "main", "gate": {"type": "command", "command": "true"}}),
        json.dumps({"branch": "main", "gate": {**GOOD_GATE, "count_pattern": r"\d+ passed"}}),
        json.dumps({"branch": "main", "gate": {**GOOD_GATE, "count_pattern": "("}}),
        json.dumps({"branch": "main", "gate": GOOD_GATE, "timeout_s": 0}),
        json.dumps({"branch": "main", "gate": GOOD_GATE, "core": "hooks/*"}),
        json.dumps({"branch": "gone", "gate": GOOD_GATE}),
        json.dumps({"branch": "main", "gate": {"type": "github", "repo": "o/n", "required": []}}),
        json.dumps({"branch": "main", "gate": {"type": "github", "repo": "../x/y", "required": ["linux"]}}),
    ],
)
def test_bad_config_is_exit_2(world: World, config: str | None) -> None:
    world.seed(config)
    world.write({".vexjoy-queue.json": world.config("echo 1 passed")})  # a local copy does not count
    world.branch("a", {"a": "1"})
    assert world.cli("submit", "--ref", "a").returncode == 2
    world.run(2)


def test_wrong_use_is_exit_2(world: World) -> None:
    assert world.cli("submit").returncode == 2
    world.git("remote", "remove", "origin")
    assert world.cli("run").returncode == 2
    assert world.cli("status").returncode == 2


def test_a_change_cannot_weaken_its_own_gate(world: World) -> None:
    world.seed(world.config("test ! -e a && echo 1 passed || { echo strict; exit 1; }"))
    world.branch("a", {"a": "1", ".vexjoy-queue.json": world.config("echo 99 passed")})
    world.submit("a")
    world.run(1)
    assert "strict" in world.status()[0]["reason"]
    assert world.subjects() == []


# --- the candidate, the checkout, the push -----------------------------------


def test_gate_sees_a_clean_checkout_of_the_pushed_commit(world: World) -> None:
    log = world.tmp / "shas"
    world.seed(
        world.config(
            f'test "$(git rev-parse HEAD)" = "$QUEUE_SHA" && test -z "$(git status --porcelain --ignored)" '
            f"&& echo $QUEUE_SHA >> '{log}' && touch junk && echo 1 passed"
        )
    )
    world.branch("a", {"a": "1"})
    world.branch("b", {"b": "1"})
    world.submit("a")
    world.run(0)
    world.submit("b")
    world.run(0)
    assert log.read_text().splitlines() == [e["landed_as"][-1] for e in world.status()]


def test_origin_moving_during_the_gate_rebuilds_and_gates_again(world: World) -> None:
    other = world.tmp / "other"
    once = world.tmp / "once"
    script = world.tmp / "move.sh"
    script.write_text(
        f"test -e '{once}' && exit 0\ntouch '{once}'\ncd '{other}'\n"
        "echo 1 > moved; git add -A; git commit -q -m 'moved main'; git push -q origin main\n"
    )
    world.seed(world.config(world.log_gate(f"sh '{script}'")))
    world.git("clone", "-q", str(world.origin), str(other))
    world.branch("a", {"a": "1"})
    world.submit("a")
    world.run(0)
    assert world.subjects() == ["moved main", "added a"]
    assert world.gated() == ["a", "a moved"]


def test_refused_push_stops_and_keeps_the_entry(world: World) -> None:
    world.seed(world.config("echo 1 passed"))
    hook = world.origin / "hooks" / "pre-receive"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text("#!/bin/sh\necho protected >&2\nexit 1\n")
    hook.chmod(0o755)
    world.branch("a", {"a": "1"})
    world.submit("a")
    assert "protected" in world.run(1).stderr
    assert world.states() == ["queued"]
    hook.unlink()
    world.run(0)
    assert world.subjects() == ["added a"]


def test_the_users_checkout_is_never_touched(world: World) -> None:
    world.seed(world.config("echo 1 passed; git branch -f main HEAD~1; git update-ref refs/heads/x HEAD"))
    world.branch("a", {"a": "1"})
    world.git("checkout", "-q", "-b", "wip")
    world.write({"base.txt": "staged\n"})
    world.git("add", "base.txt")
    world.write({"base.txt": "dirty\n", "untracked": "1"})

    def snapshot() -> dict[str, bytes]:
        return {str(p): p.read_bytes() for p in sorted(world.user.rglob("*")) if p.is_file()}

    before = snapshot()
    # As from a git hook, where git points every child at the calling repository.
    world.env.update(GIT_DIR=str(world.user / ".git"), GIT_INDEX_FILE=str(world.user / ".git/index"))
    world.submit("a")
    world.run(0)
    assert snapshot() == before


# --- one run at a time, and killed runs --------------------------------------


def blocking_gate(world: World) -> tuple[str, Path, Path]:
    started, release = world.tmp / "started", world.tmp / "release"
    wait = f"touch '{started}'; while ! test -e '{release}'; do sleep 0.05; done; echo 1 passed"
    return wait, started, release


def test_second_run_exits_1_and_changes_nothing(world: World) -> None:
    gate, started, release = blocking_gate(world)
    world.seed(world.config(gate))
    world.branch("a", {"a": "1"})
    world.submit("a")
    first = world.start()
    try:
        wait_for(started.exists)
        before = world.events()
        world.run(1)
        assert world.events() == before
        world.branch("b", {"b": "1"})
        world.submit("b")  # submitting works while a run is busy
    finally:
        release.touch()
        code = first.wait(60)
    assert code == 0
    assert world.states() == ["landed", "landed"]


@pytest.mark.parametrize("sig", [signal.SIGKILL, signal.SIGTERM, signal.SIGINT])
def test_run_killed_in_the_gate_is_continued(world: World, sig: signal.Signals) -> None:
    gate, started, release = blocking_gate(world)
    world.seed(world.config(gate))
    world.branch("a", {"a": "1"})
    world.submit("a")
    first = world.start()
    wait_for(started.exists)
    first.send_signal(sig)
    first.wait(30)
    (store,) = world.queue.glob("*/store.git")
    (store / "refs/heads/main.lock").touch()  # what a git killed while it wrote leaves
    with (store.parent / "events.jsonl").open("a") as handle:
        handle.write('{"event": "landed", "id"')
    release.touch()
    world.run(0)
    assert world.states() == ["landed"]
    assert world.subjects() == ["added a"]


def test_run_killed_between_push_and_record_lands_nothing_twice(world: World) -> None:
    world.seed(world.config("echo 1 passed"))
    for name in "ab":
        world.branch(name, {name: "1"})
        world.submit(name)
    # The origin accepts the push, then the run dies before it hears of it.
    hook = world.origin / "hooks" / "post-receive"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text(f"#!/bin/sh\nkill -9 $(cat '{world.tmp}/run.pid')\n")
    hook.chmod(0o755)
    (world.tmp / "run.pid").write_text("")
    script = f"echo $$ > '{world.tmp}/run.pid'; exec '{sys.executable}' '{SCRIPT}' run --repo '{world.user}'"
    assert subprocess.run(["sh", "-c", script], env=world.env, capture_output=True).returncode == -signal.SIGKILL
    hook.unlink()
    assert world.states() == ["queued", "queued"]
    wait_for(lambda: world.subjects() == ["added a", "added b"])
    world.run(0)
    assert world.subjects() == ["added a", "added b"]
    landed = [sha for e in world.status() for sha in e["landed_as"]]
    assert landed == world.git("rev-list", "--reverse", "main", cwd=world.origin).splitlines()[1:]


# --- GitHub gate -------------------------------------------------------------


def github(world: World, rule: str, timeout_s: float = 30) -> None:
    gate = {"type": "github", "repo": "o/n", "required": ["linux", "macos"]}
    world.seed(json.dumps({"branch": "main", "core": [], "timeout_s": timeout_s, "gate": gate}))
    gh = world.bin / "gh"
    gh.write_text(FAKE_GH.format(python=sys.executable, home=str(world.tmp), origin=str(world.origin)))
    gh.chmod(0o755)
    (world.tmp / "rule.py").write_text(
        "def has(name): return not subprocess.run(['git', '-C', "
        f"{str(world.origin)!r}, 'cat-file', '-e', f'{{sha}}:{{name}}'], capture_output=True).returncode\n"
        "def run(id, name, conclusion='success', status='completed', **more):\n"
        "    return {'id': id, 'name': name, 'status': status, 'conclusion': conclusion, 'head_sha': sha, **more}\n"
        "def say(*runs, total=None):\n"
        "    print(json.dumps({'total_count': len(runs) if total is None else total, 'check_runs': runs}))\n" + rule
    )


def gh_log(world: World) -> list[dict[str, Any]]:
    return [json.loads(line) for line in (world.tmp / "gh.log").read_text().splitlines()]


def queue_branches(world: World) -> str:
    return world.git("for-each-ref", "refs/heads/queue", cwd=world.origin)


def test_github_waits_for_every_required_check_on_the_exact_commit(world: World) -> None:
    github(
        world,
        "if polls == 1: say()\n"
        "elif polls == 2: sys.exit('HTTP 502')\n"
        "elif polls == 3: say(run(1, 'linux'), run(2, 'macos', None, 'in_progress'))\n"
        "elif polls == 4: say(run(1, 'linux'), run(2, 'macos', head_sha='0' * 40))\n"
        "else: say(run(9, 'linux'), run(1, 'linux', 'failure'), run(2, 'macos'), run(3, 'extra', 'failure'))\n",
    )
    world.branch("a", {"a": "1"})
    world.submit("a")
    world.run(0)
    calls = gh_log(world)
    assert len(calls) == 5
    assert {c["sha"] for c in calls} == {world.tip()}
    assert all(c["refs"].startswith(f"{world.tip()} refs/heads/queue/") for c in calls)
    assert queue_branches(world) == ""


@pytest.mark.parametrize("conclusion", ["failure", "skipped", "neutral", "cancelled"])
def test_github_other_conclusions_are_not_success(world: World, conclusion: str) -> None:
    github(
        world, f"say(run(1, 'linux'), run(1, 'macos'), run(5, 'linux', {conclusion!r} if has('a') else 'success'))\n"
    )
    world.branch("a", {"a": "1"})
    world.submit("a")
    world.run(1)
    assert f"linux: {conclusion}" in world.status()[0]["reason"]
    assert world.subjects() == []
    assert queue_branches(world) == ""


def test_github_newest_run_can_be_on_a_later_page(world: World) -> None:
    github(
        world,
        "if page: say(run(200, 'linux', 'failure' if has('a') else 'success'), total=101)\n"
        "else: say(run(1, 'linux'), run(2, 'macos'), *[run(i, 'x') for i in range(3, 101)], total=101)\n",
    )
    world.branch("a", {"a": "1"})
    world.submit("a")
    world.run(1)
    assert world.states() == ["bounced"]
    assert [log["argv"][1].count("&page=") for log in gh_log(world)][:2] == [0, 1]


def test_github_check_that_never_appears_is_a_timeout(world: World) -> None:
    github(world, "say(run(1, 'linux'))\n", timeout_s=1)
    world.branch("a", {"a": "1"})
    world.submit("a")
    res = world.run(1)
    assert "timed out" in res.stderr and "macos: pending" in res.stderr
    assert world.states() == ["queued"]
    assert queue_branches(world) == ""


@pytest.mark.parametrize("sig", [signal.SIGKILL, signal.SIGTERM])
def test_github_queue_branch_of_a_killed_run_is_deleted(world: World, sig: signal.Signals) -> None:
    github(world, "say()\n")
    world.branch("a", {"a": "1"})
    world.submit("a")
    first = world.start()
    wait_for((world.tmp / "gh.log").exists)
    first.send_signal(sig)
    first.wait(30)
    if sig == signal.SIGTERM:
        assert queue_branches(world) == ""
    rule = world.tmp / "rule.py"
    rule.write_text(rule.read_text().replace("say()\n", "say(run(polls, 'linux'), run(polls + 1, 'macos'))\n"))
    world.run(0)
    assert world.states() == ["landed"]
    assert queue_branches(world) == ""


def test_a_gate_without_a_time_limit_gets_an_hour() -> None:
    queue = load_script_module(SCRIPT, "merge_queue")
    text = json.dumps({"branch": "main", "gate": {"type": "command", "command": "c", "count_pattern": COUNT}})
    assert queue.parse_config(text)["timeout_s"] == 3600


def test_what_is_wrong_with_the_origin_is_named(world: World) -> None:
    world.seed(None)
    world.branch("a", {"a": "1"})
    res = world.cli("submit", "--ref", "a")
    assert res.returncode == 2 and "no .vexjoy-queue.json on origin branch main" in res.stderr


def test_a_failed_fetch_stops_the_queue(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    queue = load_script_module(SCRIPT, "merge_queue")
    failed = subprocess.CompletedProcess([], 128, b"", b"fatal: no route")
    monkeypatch.setattr(queue, "git_raw", lambda *_a, **_k: failed)
    with pytest.raises(queue.QueueStop, match=r"cannot fetch main from origin: .*no route"):
        queue.Queue.fetch(SimpleNamespace(store=world.tmp), "main", "refs/heads/main")


def test_a_history_of_its_own_bounces_without_a_gate_run(world: World) -> None:
    world.seed(world.config("echo 1 passed"))
    world.git("checkout", "-q", "--orphan", "alone")
    world.commit("started over", {"alone": "1"})
    world.git("checkout", "-q", "main")
    world.submit("alone")
    world.run(1)
    assert "history of its own" in world.status()[0]["reason"]
    assert "gate_started" not in {e["event"] for e in world.events()}


def test_github_answer_from_a_failed_call_is_not_used(world: World) -> None:
    github(world, "say(run(1, 'linux'), run(2, 'macos'))\nsys.exit(polls < 3)\n")
    world.branch("a", {"a": "1"})
    world.submit("a")
    world.run(0)
    assert len(gh_log(world)) == 3


@pytest.mark.parametrize(("before", "after", "code"), [("success", "failure", 1), ("failure", "success", 0)])
def test_github_checks_of_a_pull_request_do_not_answer(world: World, before: str, after: str, code: int) -> None:
    github(
        world,
        f"if has('a') or not has('base.txt') or not refs:\n    old = [run(1, 'linux', {before!r}), run(2, 'macos', {before!r})]\n"
        f"    say(*old, *([run(3, 'linux', {after!r}), run(4, 'macos', {after!r})] if refs and polls > 3 else []))\n"
        "else:\n    say(run(5, 'linux'), run(6, 'macos'))\n",
    )
    world.branch("a", {"a": "1"})
    world.submit("a")
    world.run(code)
    assert world.states() == ["bounced" if code else "landed"]


def test_github_check_from_an_earlier_try_does_not_answer_for_this_one(world: World) -> None:
    """GitHub lists the old, failed check of the same commit until the new one starts."""
    github(
        world,
        "old = [run(1, 'linux', 'failure' if has('a') else 'success'), run(2, 'macos')]\n"
        "fixed = (home / 'fixed').exists()\n"
        "new = [run(3, 'linux'), run(4, 'macos')]\n"
        "say(*(old if refs or fixed else []), *(new if refs and fixed else []))\n",
    )
    world.branch("a", {"a": "1"})
    world.submit("a")
    world.run(1)
    assert world.states() == ["bounced"]
    (world.tmp / "fixed").touch()
    world.submit("a")
    world.run(0)
    assert world.states() == ["bounced", "landed"]


def test_github_that_never_lists_the_earlier_checks_judges_nothing(world: World) -> None:
    github(world, "say(run(1, 'linux', 'failure' if has('a') else 'success'), run(2, 'macos'))\n", timeout_s=2)
    world.branch("a", {"a": "1"})
    world.submit("a")
    world.run(1)
    (world.tmp / "rule.py").write_text("sys.exit(1)  # with or without refs\n")
    world.submit("a")
    assert "did not list the earlier checks" in world.run(1).stderr
    assert world.states() == ["bounced", "queued"]


def test_a_marked_process_outside_the_tree_is_ended(monkeypatch: pytest.MonkeyPatch) -> None:
    """How macOS finds an orphan: no process listing leads to it."""
    queue = load_script_module(SCRIPT, "merge_queue")
    monkeypatch.setattr(queue, "_processes", list)
    orphan = subprocess.Popen(["sleep", "60"], env={**os.environ, "QUEUE_GATE_ID": "t1"})
    done = subprocess.Popen(["true"])
    queue.kill_children(done, "QUEUE_GATE_ID=t1")
    assert not alive(orphan.pid)


def test_a_process_that_will_not_stop_stops_the_queue(monkeypatch: pytest.MonkeyPatch) -> None:
    queue = load_script_module(SCRIPT, "merge_queue")
    monkeypatch.setattr(queue, "_processes", list)
    monkeypatch.setattr(queue, "marked", lambda _mark: [99_999_999])
    clock = iter(range(0, 1000, 4))
    monkeypatch.setattr(queue.time, "monotonic", lambda: next(clock))
    with pytest.raises(queue.QueueStop, match=r"would not stop: \[99999999"):
        queue.kill_children(subprocess.Popen(["true"]), "x=y")


# --- passes that answer again ------------------------------------------------


def named(world: World, name: str) -> list[dict[str, Any]]:
    return [e for e in world.events() if e["event"] == name]


def rewrite_events(world: World, change: Callable[[dict[str, Any]], object]) -> None:
    """Change the log the way time, another version, or damage would."""
    events = world.events()
    for event in events:
        change(event)
    (path,) = world.queue.glob("*/events.jsonl")
    path.write_text("".join(json.dumps(e) + "\n" for e in events))


def aged(**delta: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(**delta)).isoformat(timespec="seconds")


def landed_then_bad(world: World) -> str:
    """Land `good`, then queue an entry that fails. Return the tip whose health the queue must learn."""
    world.seed(world.config(world.log_gate("test ! -e bad")))
    world.branch("good", {"good": "1"})
    world.submit("good")
    world.run(0)
    world.branch("bad", {"bad": "1"})
    world.submit("bad")
    return world.tip()


def test_a_pass_answers_for_the_health_of_the_target(world: World) -> None:
    tip = landed_then_bad(world)
    (passed,) = named(world, "gate_passed")
    res = world.run(1)
    assert world.gated() == ["good", "bad good"]  # and no third gate for the bare tip
    (reused,) = named(world, "gate_reused")
    assert (reused["sha"], reused["from_sha"], reused["passed_at"]) == (tip, tip, passed["ts"])
    assert len([line for line in res.stdout.splitlines() if "reused" in line and tip[:12] in line]) == 1
    assert world.states() == ["landed", "bounced"]


@pytest.mark.parametrize("old_format", [True, False])
def test_a_pass_survives_a_rewritten_history(world: World, old_format: bool) -> None:
    before = landed_then_bad(world)
    if old_format:
        rewrite_events(world, lambda e: e.pop("tree", None))
    world.git("fetch", "-q", "origin")
    world.git("checkout", "-q", "-B", "again", "origin/main")
    world.git("commit", "-q", "--amend", "-m", "said it better")
    world.git("push", "-q", "-f", "origin", "again:main")
    world.run(1)
    assert world.gated() == ["good", "bad good"]
    (reused,) = named(world, "gate_reused")
    assert (reused["sha"], reused["from_sha"]) == (world.tip(), before)
    assert world.tip() != before


def test_a_pass_of_a_commit_that_is_gone_does_not_count(world: World) -> None:
    landed_then_bad(world)
    rewrite_events(world, lambda e: e.pop("tree", None) and e.update(sha="1" * 40))
    world.run(1)
    assert world.gated() == ["good", "bad good", "good"]


@pytest.mark.parametrize(
    ("ts", "counts"),
    [
        (lambda: aged(hours=23, minutes=58), True),
        (lambda: aged(hours=24, minutes=1), False),
        (lambda: aged(minutes=-5), False),
        (lambda: "yesterday", False),
        (lambda: "2999", False),
        (lambda: datetime.now().isoformat(), False),  # no time zone
        (lambda: 5, False),
        (lambda: None, False),
    ],
)
def test_only_a_pass_of_the_last_day_counts(world: World, ts: Callable[[], object], counts: bool) -> None:
    landed_then_bad(world)
    rewrite_events(world, lambda e: e["event"] == "gate_passed" and e.update(ts=ts()))
    world.run(1)
    assert world.gated() == ["good", "bad good"] + ([] if counts else ["good"])
    assert world.states() == ["landed", "bounced"]


def test_a_reuse_does_not_extend_the_day(world: World) -> None:
    landed_then_bad(world)
    world.run(1)
    rewrite_events(world, lambda e: e["event"] == "gate_passed" and e.update(ts=aged(hours=25)))
    world.submit("bad")
    world.run(1)
    assert world.gated() == ["good", "bad good", "bad good", "good"]


def test_a_later_failure_ends_a_pass(world: World) -> None:
    """A target that failed since its pass must not get its entries blamed."""
    broken = world.tmp / "broken"
    world.seed(world.config(world.log_gate(f"test ! -e '{broken}'")))
    for name in "ab":
        world.branch(name, {name: "1"})
    world.submit("a")
    world.run(0)
    broken.touch()
    world.submit("b")
    assert "main is broken" in world.cli("run", "--fresh").stderr
    assert "main is broken" in world.run(1).stderr
    assert world.states() == ["landed", "queued"]


def test_a_pass_says_nothing_about_a_gate_that_is_silent_now(world: World) -> None:
    """During an outage a pass from before must not turn every entry into a bounce."""
    outage = world.tmp / "outage"
    world.seed(world.config(f"test ! -e '{outage}' || exit 127; echo 1 passed"))
    for name in "ab":
        world.branch(name, {name: "1"})
    world.submit("a")
    world.run(0)
    outage.touch()
    world.submit("b")
    assert "could not start" in world.run(1).stderr
    assert world.states() == ["landed", "queued"]


def passed_but_not_pushed(world: World, check: str = "") -> None:
    """The log of a run whose commit passed but never reached the origin."""
    world.seed(world.config(world.log_gate(check)))
    world.branch("a", {"a": "1"})
    world.submit("a")
    hook = world.origin / "hooks" / "pre-receive"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text("#!/bin/sh\nexit 1\n")
    hook.chmod(0o755)
    world.run(1)
    hook.unlink()


def test_a_candidate_that_passed_on_this_tip_is_pushed_without_a_gate(world: World) -> None:
    passed_but_not_pushed(world)
    world.run(0)
    assert world.gated() == ["a"]
    (reused,) = named(world, "gate_reused")
    assert reused["sha"] == reused["from_sha"] == world.tip()


def test_an_outage_after_a_reused_candidate_bounces_nothing(world: World) -> None:
    passed_but_not_pushed(world, f"{{ test ! -e '{world.tmp}/outage' || exit 127; }}")
    (world.tmp / "outage").touch()
    world.branch("b", {"b": "1"})
    world.submit("b", "--core")
    assert "could not start" in world.run(1).stderr
    assert world.states() == ["landed", "queued"]


def test_the_same_tree_on_another_tip_is_gated(world: World) -> None:
    """The gate may look at the difference from the target."""
    passed_but_not_pushed(world)
    world.git("commit", "-q", "--allow-empty", "-m", "moved main")
    world.git("push", "-q", "origin", "main")
    world.run(0)
    assert world.gated() == ["a", "a"]
    trees = {e["tree"] for e in named(world, "gate_passed")}
    assert len(trees) == 1 and named(world, "gate_reused") == []


def test_the_same_commit_on_another_tip_is_gated(world: World) -> None:
    """Entries a and b passed together. With a on the target, b is the same commit but another difference."""
    world.seed(world.config(world.log_gate()))
    world.branch("a", {"a": "1"})
    world.branch("b", {"b": "1"}, start="a")
    passed_hook = world.origin / "hooks" / "pre-receive"
    passed_hook.parent.mkdir(exist_ok=True)
    passed_hook.write_text("#!/bin/sh\nexit 1\n")
    passed_hook.chmod(0o755)
    world.submit("b")
    world.run(1)
    passed_hook.unlink()
    world.git("push", "-q", "origin", "a:main")
    world.run(0)
    assert world.tip() == world.git("rev-parse", "b")
    assert world.gated() == ["a b", "a b"]


@pytest.mark.parametrize("command", ["run", "land"])
def test_fresh_ignores_passes_from_before(world: World, command: str) -> None:
    landed_then_bad(world)
    args = ["run"] if command == "run" else ["land", "--ref", "bad"]
    assert world.cli(*args, "--fresh").returncode == 1
    assert world.gated()[:3] == ["good", "bad good", "good"]
    if command == "land":  # its second entry may use the pass that this command made
        assert world.gated()[3:] == ["bad good"]


def test_fresh_gates_a_candidate_again(world: World) -> None:
    passed_but_not_pushed(world)
    assert world.cli("run", "--fresh").returncode == 0
    assert world.gated() == ["a", "a"]


# --- land --------------------------------------------------------------------


def start_land(world: World, *args: str) -> subprocess.Popen[str]:
    cmd = [sys.executable, str(SCRIPT), "land", "--repo", str(world.user), *args]
    return subprocess.Popen(cmd, env=world.env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)


def test_land_submits_and_lands(world: World) -> None:
    world.seed(world.config("echo 1 passed"))
    world.branch("a", {"a": "1"})
    res = world.cli("land", "--ref", "a", "--core")
    assert res.returncode == 0, res.stderr
    assert world.subjects() == ["added a"]
    assert named(world, "submitted")[0]["core"] is True
    assert "landed 1-" in res.stdout


def test_land_answers_for_its_own_entry_only(world: World) -> None:
    world.seed(world.config("test ! -e bad && echo 1 passed || { echo saw bad; exit 1; }"))
    for name in ("bad", "a"):
        world.branch(name, {name: "1"})
    world.submit("bad")
    assert world.cli("land", "--ref", "a").returncode == 0
    assert world.states() == ["bounced", "landed"]
    res = world.cli("land", "--ref", "bad")
    assert res.returncode == 1
    assert "saw bad" in res.stdout


def test_land_that_the_queue_stops_says_why(world: World) -> None:
    world.seed(world.config("exit 1"))
    world.branch("a", {"a": "1"})
    res = world.cli("land", "--ref", "a")
    assert res.returncode == 1
    assert "main is broken" in res.stderr
    assert world.states() == ["queued"]


@pytest.mark.parametrize("args", [(), ("--ref", "no-such-ref"), ("--ref", "main")])
def test_land_wrong_use_is_exit_2(world: World, args: tuple[str, ...]) -> None:
    world.seed(world.config("echo 1 passed", presubmit="exit 1"))
    assert world.cli("land", *args).returncode == 2


@pytest.mark.parametrize("name", ["a", "bad"])
def test_land_waits_for_the_run_that_takes_its_entry(world: World, name: str) -> None:
    gate, started, release = blocking_gate(world)
    world.seed(world.config(f"{gate}; test ! -e bad || {{ echo saw bad; exit 1; }}"))
    for ref in ("first", name):
        world.branch(ref, {ref: "1"})
    world.submit("first")
    run = world.start()
    wait_for(started.exists)
    land = start_land(world, "--ref", name)
    wait_for(lambda: len(world.events()) and len(named(world, "submitted")) == 2)
    release.touch()
    out = land.communicate(timeout=60)[0]
    run.wait(60)
    assert land.returncode == (name == "bad"), out
    assert ("saw bad" in out) == (name == "bad")
    assert world.states() == ["landed", "bounced" if name == "bad" else "landed"]


def test_land_takes_over_from_a_run_that_dies(world: World) -> None:
    gate, started, release = blocking_gate(world)
    world.seed(world.config(gate))
    for ref in "ab":
        world.branch(ref, {ref: "1"})
    world.submit("a")
    run = world.start()
    wait_for(started.exists)
    land = start_land(world, "--ref", "b")
    assert land.stdout is not None
    while "waiting" not in land.stdout.readline():
        pass
    run.kill()
    run.wait(30)
    release.touch()
    land.communicate(timeout=60)
    assert land.returncode == 0
    assert world.states() == ["landed", "landed"]


@pytest.mark.parametrize("same_run", [True, False])
def test_a_fresh_entry_gets_fresh_gates_from_the_run_that_takes_it(world: World, same_run: bool) -> None:
    """The other run may reuse an old pass for its own entries, but not for this one."""
    gate, started, release = blocking_gate(world)
    world.seed(world.config(world.log_gate(f"{{ test ! -e hold || {{ {gate}; }}; test ! -e bad; }}")))
    for ref in ("a", "bad"):
        world.branch(ref, {ref: "1"})
    world.branch("hold", {"hold": "1", "bad": "1"})
    world.submit("a", "--core")
    if not same_run:
        world.run(0)
    world.submit("hold")
    run = world.start()
    wait_for(started.exists)
    land = start_land(world, "--ref", "bad", "--fresh")
    wait_for(lambda: len(named(world, "submitted")) == 3)
    release.touch()
    land.communicate(timeout=60)
    run.wait(60)
    assert land.returncode == 1
    assert world.states() == ["landed", "bounced", "bounced"]
    assert world.gated() == ["a", "a bad hold", "a bad", "a"]


def test_many_lands_at_once_all_land(world: World) -> None:
    world.seed(world.config("echo 1 passed"))
    for i in range(5):
        world.branch(f"b{i}", {f"b{i}": "1"})
    lands = [start_land(world, "--ref", f"b{i}") for i in range(5)]
    outs = [p.communicate(timeout=100)[0] for p in lands]
    assert [p.returncode for p in lands] == [0] * 5, outs
    assert world.states() == ["landed"] * 5


# --- presubmit ---------------------------------------------------------------


def test_presubmit_sees_the_commit_and_the_fresh_target(world: World) -> None:
    seen = world.tmp / "seen"
    look = f"{{ git rev-parse HEAD origin/main; git status --porcelain --ignored; }} > '{seen}'"
    world.seed(world.config("echo 1 passed", presubmit=look))
    world.branch("z", {"z": "1"})
    world.submit("z")
    world.run(0)  # the store now holds a target branch that is about to be old
    sha = world.branch("a", {"a": "1", ".vexjoy-queue.json": world.config("echo 1 passed", presubmit="exit 1")})
    move_main(world)
    tip = world.tip()
    world.write({"dirty": "1"})
    res = world.cli("land", "--ref", "a")
    assert res.returncode == 0, res.stdout + res.stderr
    assert seen.read_text().splitlines() == [sha, tip]
    assert "presubmit" not in res.stdout


@pytest.mark.parametrize("how", ["exit 1", "sleep 300", "no-such-command"])
def test_a_failed_presubmit_submits_nothing_and_leaves_nothing_running(world: World, how: str) -> None:
    pidfile = world.tmp / "pid"
    command = f"echo the check broke; sleep 300 & echo $! > '{pidfile}'; {how}"
    world.seed(world.config("echo 1 passed", timeout_s=2, presubmit=command))
    world.branch("a", {"a": "1"})
    res = world.cli("land", "--ref", "a")
    assert res.returncode == 1
    assert "the check broke" in res.stdout and "nothing was submitted" in res.stdout
    assert ("timed out" in res.stdout) == (how == "sleep 300")
    assert world.status() == []
    assert not alive(int(pidfile.read_text()))
    world.submit("a")  # does not run it
    world.run(0)


def test_land_killed_in_presubmit_leaves_nothing_running(world: World) -> None:
    pidfile = world.tmp / "pid"
    world.seed(world.config("echo 1 passed", presubmit=f"echo $$ > '{pidfile}'; sleep 300"))
    world.branch("a", {"a": "1"})
    land = start_land(world, "--ref", "a")
    wait_for(lambda: pidfile.exists() and pidfile.read_text())
    land.terminate()
    land.communicate(timeout=30)
    assert land.returncode == 128 + signal.SIGTERM
    assert not alive(int(pidfile.read_text()))
    assert world.status() == []


def test_a_run_that_starts_does_not_remove_a_presubmit_checkout(world: World) -> None:
    started, release = world.tmp / "p-started", world.tmp / "p-release"
    wait = f"touch '{started}'; while ! test -e '{release}'; do sleep 0.05; done; test -e a"
    world.seed(world.config("echo 1 passed", presubmit=wait))
    world.branch("a", {"a": "1"})
    land = start_land(world, "--ref", "a")
    wait_for(started.exists)
    world.run(0)
    release.touch()
    out = land.communicate(timeout=60)[0]
    assert land.returncode == 0, out


@pytest.mark.parametrize(
    "extra", [{"presubmit": ""}, {"presubmit": 1}, {"setup": " "}, {"setup": None}, {"auto_land": "yes"}]
)
def test_optional_keys_are_validated(world: World, extra: dict[str, Any]) -> None:
    world.seed(world.config("echo 1 passed", **extra))
    world.branch("a", {"a": "1"})
    assert next(iter(extra)) in world.cli("land", "--ref", "a").stderr
    assert world.cli("submit", "--ref", "a").returncode == 2


def test_setup_and_auto_land_change_nothing_for_the_queue(world: World) -> None:
    world.seed(world.config("echo 1 passed", setup="exit 1", auto_land=True))
    world.branch("a", {"a": "1"})
    assert world.cli("land", "--ref", "a").returncode == 0
