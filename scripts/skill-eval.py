#!/usr/bin/env python3
"""Ship a skill edit only when a blinded A/B run shows that it helps. Drop it when it regresses or adds nothing.

  start    Pack the old and the new skill under random labels. Prints one prompt per case and label.
  collect  Run each case's hidden check on every answer. A missing answer fails. Prints the judge prompts.
  judge    Record a blind judge's pick for one case.
  run      Do all of it after `start`: headless Claude answers and judges every case, then the verdict.
           Under another harness it refuses: give the printed prompts to that harness's own agents.
  verdict  Ship or drop. Writes the record that the gate reads.
  gate     Exit 0 only when every skill changed since --base has a record for exactly its current text.
  audit    List what needs an eval, a trim, or a second look. Changes nothing.

Cases and results stay on this machine, never in the repo: ``$VEXJOY_SKILL_CASES`` or
``~/.local/share/vexjoy/skill-evals``. Without that folder the gate has nothing to judge by and passes.
Cases live there in ``<skill>.json``:
  {"cases": [{"id": "...", "task": "...", "check": "python that reads the answer file sys.argv[1]", "judge": "what better means"}]}
A case needs ``check``, ``judge``, or both. Three cases at least. Write them from real failures.

Verdict: any case that passed before and fails now is a regression, and so are more judge losses than wins. An edit
that makes the skill longer must also win something. A shorter skill ships when nothing got worse, which is how
``start --ablate "Heading"`` finds a section with zero lift. ``--ablate`` tests a skill without that section.

Exit codes: 0 ship or pass, 1 drop or fail, 2 wrong use.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from types import ModuleType
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))  # planted-bug: ok - position only
from lib.script_loader import load_script_module

CHECK_SECONDS = 300
ROOTS = ("skills", ".agents/skills")
MIN_CASES = 3
JUDGES = 2
AGENT_TIMEOUT_S = 900
STALE_DAYS = 90
LONG_LINES = 200

RUN_PROMPT = """{skill}Do this task:

{task}

Write your whole answer to the file {out}. Read nothing else in the folders above it. Do not start subagents.
Do not mention any instructions file you were given.
"""
JUDGE_PROMPT = """Two people answered one task. You do not know who they are or how they worked.

Task: {task}

Answer P: {p}
Answer Q: {q}

Better means: {better}
Read both files. Check their claims where you can. Length and confidence are not quality.
Reply with P, Q, or tie, then the one difference that decided it.
"""


class UsageError(RuntimeError):
    """The command cannot run as asked."""


def _git(repo: Path, *args: str) -> str:
    env = {k: v for k, v in os.environ.items() if k not in {"GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"}}
    cmd = ["git", "-C", str(repo), *args]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", env=env, check=False)
    if proc.returncode:
        raise UsageError(f"git {args[0]} failed: {proc.stderr.strip()[:300]}")
    return proc.stdout


def _runs() -> Path:
    # Outside the home folder: an agent also loads each AGENTS.md above its folder, and that would hide what the skill does.
    default = Path(tempfile.gettempdir()) / f"vexjoy-skill-evals-{os.getuid() if hasattr(os, 'getuid') else 'user'}"
    return Path(os.environ.get("VEXJOY_SKILL_EVAL_DIR") or default)


def _store() -> Path:
    default = Path.home() / ".local" / "share" / "vexjoy" / "skill-evals"
    return Path(os.environ.get("VEXJOY_SKILL_CASES") or default)


def skill_dirs(repo: Path) -> dict[str, Path]:
    """Skill name to its folder."""
    found: dict[str, Path] = {}
    for root in ROOTS:
        for path in sorted((repo / root).glob("**/SKILL.md")):
            found[path.parent.name] = path.parent
    return found


def _texts(folder: Path) -> dict[str, str]:
    """The instructions a model reads: every Markdown file, with Unix line ends."""
    files = sorted(folder.rglob("*.md")) if folder.is_dir() else []
    return {f.relative_to(folder).as_posix(): f.read_text(encoding="utf-8") for f in files}


def digest(texts: dict[str, str]) -> str:
    return hashlib.sha256(json.dumps(texts, sort_keys=True).encode()).hexdigest()


def old_texts(repo: Path, folder: Path, base: str) -> dict[str, str]:
    prefix = folder.relative_to(repo).as_posix() + "/"
    names = [
        p for p in _git(repo, "ls-tree", "-r", "--name-only", "-z", base, "--", prefix).split("\0") if p.endswith(".md")
    ]
    return {name.removeprefix(prefix): _git(repo, "show", f"{base}:{name}") for name in names}


def without_section(text: str, heading: str) -> str:
    """*text* without the section under *heading*, its subsections included."""
    out: list[str] = []
    level = 0
    hit = False
    for line in text.splitlines(keepends=True):
        match = re.match(r"(#+)\s+(.*?)\s*$", line)
        if match and level and len(match[1]) <= level:
            level = 0
        if match and not level and match[2] == heading:
            level, hit = len(match[1]), True
        if not level:
            out.append(line)
    if not hit:
        raise UsageError(f"no section named {heading!r}")
    return "".join(out)


def load_cases(name: str) -> list[dict[str, str]]:
    path = _store() / f"{name}.json"
    if not path.is_file():
        raise UsageError(f"no cases: write {path} first, from real failures")
    cases = json.loads(path.read_text(encoding="utf-8"))["cases"]
    if len(cases) < MIN_CASES or len({c["id"] for c in cases}) != len(cases):
        raise UsageError(f"{path.name} needs at least {MIN_CASES} cases with unique ids")
    if any(not (c.get("check") or c.get("judge")) for c in cases):
        raise UsageError(f"{path.name}: every case needs a check, a judge line, or both")
    return cases


def _load(args: argparse.Namespace) -> dict[str, Any]:
    for path in sorted(_runs().glob(f"{args.skill}-*/state.json"), reverse=True):
        state = json.loads(path.read_text(encoding="utf-8"))
        if state["skill"] == args.skill:  # The pattern for `review` also finds `review-notes`.
            return state
    raise UsageError(f"no eval run for {args.skill}: run `start` first")


def _save(state: dict[str, Any]) -> None:
    (Path(state["dir"]) / "state.json").write_text(json.dumps(state, indent=1), encoding="utf-8")


def cmd_start(args: argparse.Namespace) -> int:
    folder = skill_dirs(args.repo).get(args.skill)
    if folder is None:
        raise UsageError(f"no skill named {args.skill}")
    cases = load_cases(args.skill)
    now = _texts(folder)
    if args.ablate:
        old, new = now, {**now, "SKILL.md": without_section(now["SKILL.md"], args.ablate)}
    else:
        old, new = old_texts(args.repo, folder, args.base), now
    if old == new:
        raise UsageError("the skill did not change")
    run = _runs() / f"{args.skill}-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%f')}"
    runs = _runs()
    runs.mkdir(parents=True, exist_ok=True, mode=0o700)
    if hasattr(os, "getuid") and runs.stat().st_uid != os.getuid():
        raise UsageError(f"{runs} belongs to another user: set VEXJOY_SKILL_EVAL_DIR")
    run.mkdir(parents=True, mode=0o700)
    state: dict[str, Any] = {
        "dir": str(run), "skill": args.skill, "ablate": args.ablate, "old": digest(old), "new": digest(new),
        "grew": sum(map(len, new.values())) > sum(map(len, old.values())), "model": args.model, "cases": [], "picks": [], "judge_boxes": [],
    }  # fmt: skip
    for case in cases:
        arms = [("old", old), ("new", new)]
        random.SystemRandom().shuffle(arms)
        row: dict[str, Any] = {**case, "arms": {}}
        for label, (arm, texts) in zip("PQ", arms, strict=True):
            # Each answer gets its own unnamed folder, so nothing on disk says which arm it is.
            box = _runs() / f"b-{secrets.token_hex(4)}"
            for name, text in texts.items():
                (box / "skill" / name).parent.mkdir(parents=True, exist_ok=True)
                (box / "skill" / name).write_text(text, encoding="utf-8")
            box.mkdir(parents=True, exist_ok=True)
            read = f"Read {box / 'skill' / 'SKILL.md'} and follow it.\n\n" if texts else ""
            (box / "task.txt").write_text(
                RUN_PROMPT.format(skill=read, task=case["task"], out=box / "answer.md"), encoding="utf-8"
            )
            row["arms"][label] = {"arm": arm, "box": str(box)}
            print(f"RUN {case['id']} {label}: {box / 'task.txt'}")
        state["cases"].append(row)
    _save(state)
    print("Give each file above to one fresh agent, all on the same model. Then run `collect`.")
    return 0


def cmd_collect(args: argparse.Namespace) -> int:
    state = _load(args)
    for case in state["cases"]:
        for label, arm in case["arms"].items():
            answer = Path(arm["box"]) / "answer.md"
            arm["answered"] = answer.is_file() and bool(answer.read_text(encoding="utf-8").strip())
            arm["passed"] = arm["answered"]
            if arm["answered"] and case.get("check"):
                cmd = [sys.executable, "-c", case["check"], str(answer)]
                arm["passed"] = (
                    subprocess.run(cmd, capture_output=True, timeout=CHECK_SECONDS, check=False).returncode == 0
                )
            print(
                f"{case['id']} {label}: {'pass' if arm['passed'] else 'FAIL'}{'' if arm['answered'] else ' (no answer)'}"
            )
        if case.get("judge") and all(a["answered"] for a in case["arms"].values()):
            for number in range(1, JUDGES + 1):
                box = _runs() / f"j-{secrets.token_hex(4)}"
                box.mkdir(parents=True)
                state["judge_boxes"].append(str(box))
                for label, arm in case["arms"].items():
                    shutil.copy(Path(arm["box"]) / "answer.md", box / f"{label}.md")
                text = JUDGE_PROMPT.format(task=case["task"], p=box / "P.md", q=box / "Q.md", better=case["judge"])
                (box / "judge.txt").write_text(text, encoding="utf-8")
                print(f"JUDGE {number} {case['id']}: {box / 'judge.txt'}")
    state["collected"] = True
    _save(state)
    return 0


def cmd_judge(args: argparse.Namespace) -> int:
    state = _load(args)
    case = next((c for c in state["cases"] if c["id"] == args.case), None)
    if case is None or not case.get("judge") or not state.get("collected"):
        raise UsageError(f"no judged case {args.case} is ready")
    state["picks"] = [p for p in state["picks"] if (p["case"], p["judge"]) != (args.case, args.judge)]
    arm = "tie" if args.pick == "tie" else case["arms"][args.pick]["arm"]
    state["picks"].append({"case": args.case, "judge": args.judge, "arm": arm, "why": args.why})
    _save(state)
    return 0


def decide(cases: list[dict[str, Any]], picks: list[dict[str, Any]], grew: bool) -> tuple[bool, str]:
    """(ship, reason) from check results and judge picks."""
    by_arm = [{a["arm"]: a["passed"] for a in c["arms"].values()} for c in cases]
    lost = [c["id"] for c, r in zip(cases, by_arm, strict=True) if r["old"] and not r["new"]]
    gained = [c["id"] for c, r in zip(cases, by_arm, strict=True) if r["new"] and not r["old"]]
    wins, losses = (sum(p["arm"] == arm for p in picks) for arm in ("new", "old"))
    score = f"checks +{len(gained)} -{len(lost)}, judges {wins} new, {losses} old, {len(picks) - wins - losses} tie"
    if lost:
        return False, f"regressed on {', '.join(lost)} ({score})"
    if losses > wins:
        return False, f"judges preferred the old text ({score})"
    if grew and not gained and wins == losses:
        return False, f"longer with zero lift ({score})"
    return True, score


def cmd_verdict(args: argparse.Namespace) -> int:
    state = _load(args)
    if not state.get("collected"):
        raise UsageError("run `collect` first")
    want = {(c["id"], n) for c in state["cases"] for n in range(1, JUDGES + 1)
            if c.get("judge") and all(a["answered"] for a in c["arms"].values())}  # fmt: skip
    missing = want - {(p["case"], p["judge"]) for p in state["picks"]}
    if missing:
        raise UsageError(f"missing judge picks: {sorted(missing)}")
    if not any(a["passed"] for c in state["cases"] for a in c["arms"].values()):
        raise UsageError("no answer passed on either side, so the run shows nothing: fix the cases or the runs")
    ship, why = decide(state["cases"], state["picks"], state["grew"])
    rows = [{"case": c["id"], **{a["arm"]: a["passed"] for a in c["arms"].values()}} for c in state["cases"]]
    record = {
        "skill": state["skill"], "verdict": "ship" if ship else "drop", "why": why, "old": state["old"],
        "new": state["new"], "ablated": state["ablate"], "model": state["model"],
        "date": datetime.now(timezone.utc).date().isoformat(), "checks": rows,
        "judges": [{k: p[k] for k in ("case", "judge", "arm")} for p in state["picks"]],
    }  # fmt: skip
    out = _store() / "results" / f"{state['skill']}.json"
    if ship or not state["ablate"]:  # A failed ablation changes nothing, so the current text keeps its record.
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(record, indent=1) + "\n", encoding="utf-8")
    print(f"{'SHIP' if ship else 'DROP'} {state['skill']}: {why}")
    for case in state["cases"]:
        for arm in case["arms"].values():
            shutil.rmtree(arm["box"], ignore_errors=True)
    for box in state["judge_boxes"]:
        shutil.rmtree(box, ignore_errors=True)
    return 0 if ship else 1


def _ask(agent: ModuleType, folder: Path, prompt: Path, model: str) -> str:
    """The reply of one fresh headless agent."""
    # The live rules are installed under the home folder. An agent that reads them follows, or judges by, those
    # and not the text under test. So: no shell, no installed skills, and no reading there. Runs live in the temp folder.
    cmd, data = agent.command(
        "claude", model, "medium", folder, folder / "report.txt", prompt.read_text(encoding="utf-8"), ("Read", "Write")
    )
    cmd += ["--disable-slash-commands", "--disallowedTools", "Read(~/**)"]
    code, output = agent._call(cmd, folder, AGENT_TIMEOUT_S, data)
    if code:
        raise UsageError(f"an agent failed in {folder}: exit {code}: {output[-300:]}")
    return output


def cmd_run(args: argparse.Namespace) -> int:
    """Answer, check, judge, and decide. Safe to repeat: finished answers and picks are kept."""
    detect = load_script_module(Path(__file__).with_name("detect-workflow-capability.py"), "detect_harness")
    harness = detect.detect_harness(dict(os.environ))
    if harness not in ("claude-code", "unknown"):
        raise UsageError(
            f"`run` starts Claude, and this is {harness}. Give each file that `start` printed to a fresh agent of this "
            "harness, then use `collect`, `judge`, and `verdict`"
        )
    agent = load_script_module(Path(__file__).with_name("external-agent.py"), "external_agent")
    state = _load(args)
    boxes = [Path(arm["box"]) for case in state["cases"] for arm in case["arms"].values()]
    todo = [b for b in boxes if not (b / "answer.md").is_file()]
    with ThreadPoolExecutor(args.jobs) as pool:
        list(pool.map(lambda b: _ask(agent, b, b / "task.txt", state["model"]), todo))
        cmd_collect(args)
        state = _load(args)
        judged = [c["id"] for c in state["cases"] if c.get("judge") and all(a["answered"] for a in c["arms"].values())]
        jobs = [(case, number) for case in judged for number in range(1, JUDGES + 1)]
        folders = [Path(b) for b in state["judge_boxes"][-len(jobs) :]] if jobs else []
        replies = list(pool.map(lambda f: _ask(agent, f, f / "judge.txt", state["model"]), folders))
    for (case, number), reply in zip(jobs, replies, strict=True):
        match = re.match(r"\W*(P|Q|tie)\b", reply, re.IGNORECASE)
        if match is None:
            raise UsageError(f"judge {number} of {case} gave no pick: {reply[:200]}")
        pick = match[1].lower() if len(match[1]) > 1 else match[1].upper()
        print(f"judge {number} {case}: {pick}. {reply[match.end() :].strip()[:300]}")
        cmd_judge(argparse.Namespace(**vars(args), case=case, judge=number, pick=pick, why=reply[:500]))
    return cmd_verdict(args)


def _record(name: str) -> dict[str, Any]:
    path = _store() / "results" / f"{name}.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def cmd_gate(args: argparse.Namespace) -> int:
    if not _store().is_dir():
        print(f"skill-eval gate: skipped, this machine has no eval cases in {_store()}")
        return 0
    base = _git(args.repo, "merge-base", args.base, "HEAD").strip()
    bad = checked = 0
    for name, folder in skill_dirs(args.repo).items():
        now = _texts(folder)
        if now == old_texts(args.repo, folder, base):
            continue
        checked += 1
        record = _record(name)
        if record.get("new") != digest(now):
            print(f"{name}: edited, and no A/B eval covers this exact text")
        elif record["verdict"] != "ship":
            print(f"{name}: the A/B eval said drop: {record['why']}")
        else:
            continue
        bad += 1
    print(f"skill-eval gate: {checked} changed skills, {bad} without a passing eval")
    return 1 if bad else 0


def cmd_audit(args: argparse.Namespace) -> int:
    today = datetime.now(timezone.utc).date()
    rows = []
    for name, folder in skill_dirs(args.repo).items():
        texts, record = _texts(folder), _record(name)
        notes = []
        if not (_store() / f"{name}.json").is_file():
            notes.append("no eval cases")
        elif record.get("new") != digest(texts):
            notes.append("text changed since its last eval" if record else "never evaluated")
        elif (today - datetime.fromisoformat(record["date"]).date()).days > STALE_DAYS:
            notes.append(f"last eval is over {STALE_DAYS} days old")
        lines = len(texts["SKILL.md"].splitlines())
        if lines > LONG_LINES:
            sizes = re.split(r"(?m)^## ", texts["SKILL.md"])[1:]
            biggest = max(sizes, key=len).splitlines()[0] if sizes else ""
            notes.append(f"{lines} lines: try `start --ablate {biggest!r}`")
        if notes:
            rows.append((lines, name, notes))
    print(f"# Skill audit {today}: {len(rows)} skills need a look\n")
    for lines, name, notes in sorted(rows, reverse=True):
        print(f"- {name} ({lines} lines): {'; '.join(notes)}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--repo", type=Path, default=Path(__file__).resolve().parents[1])
    sub = parser.add_subparsers(dest="command", required=True)
    for name, func in (("start", cmd_start), ("collect", cmd_collect), ("judge", cmd_judge), ("verdict", cmd_verdict)):
        cmd = sub.add_parser(name)
        cmd.add_argument("--skill", required=True)
        cmd.set_defaults(func=func)
        if name == "start":
            cmd.add_argument("--base", default="origin/main")
            cmd.add_argument("--ablate", metavar="HEADING")
            cmd.add_argument("--model", required=True, help="the model that will run every case")
        if name == "judge":
            cmd.add_argument("--case", required=True)
            cmd.add_argument("--judge", type=int, required=True, choices=range(1, JUDGES + 1))
            cmd.add_argument("--pick", required=True, choices=("P", "Q", "tie"))
            cmd.add_argument("--why", required=True)
    cmd = sub.add_parser("run")
    cmd.add_argument("--skill", required=True)
    cmd.add_argument("--jobs", type=int, default=4, help="agents at a time")
    cmd.set_defaults(func=cmd_run)
    cmd = sub.add_parser("gate")
    cmd.add_argument("--base", required=True)
    cmd.set_defaults(func=cmd_gate)
    sub.add_parser("audit").set_defaults(func=cmd_audit)
    args = parser.parse_args(argv)
    args.repo = args.repo.resolve()
    try:
        return args.func(args)
    except UsageError as exc:
        print(f"skill-eval: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
