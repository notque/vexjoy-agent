#!/usr/bin/env python3
"""End-to-end golden eval: full `/do` and `/d` sessions on the e2e tasks.

Built, not launched by default. Each e2e task in tasks.json runs `--runs`
times per router as a real `claude -p "/<router> <request>"` session in a
disposable copy of fixture/ (its own git repo, no remote), with its own
CLAUDE_LEARNING_DIR and receipt dir so the owner's telemetry is untouched.

Per session it records, with wall-clock timestamps per stream event for replay:
- Skill tool calls (did the session load the routed skill: the article's
  skill-load metric), Agent tool calls and their subagent types (main vs dispatch)
- the final reply, cost, and duration
- acceptance checks from tasks.json (commands in the run dir, reply regexes)
- a rubric grade of the final reply by `claude -p --model <grader>` (pass per criterion)

The sessions load the INSTALLED skills (~/.claude/skills/d, ~/.claude/scripts).
The runner refuses unless the installed /d SKILL.md and d_gate.py match this
checkout (install this branch first), and refuses without `--launch`.

Usage:
  nice -n 10 python3 scripts/golden_eval/run_e2e.py --out-dir <fresh dir> --runs 2 --launch
  python3 scripts/golden_eval/run_e2e.py --estimate
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
SCRIPTS_DIR = REPO / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))
FIXTURE = HERE / "fixture"
TASKS = HERE / "tasks.json"
ROUTERS = ("d", "do")
SESSION_TIMEOUT_S = 1800
_SAFE_TOKENS_PER_SECOND = 62_500.0
_MIN_RESCORE_PAUSE_S = 0.05
# Tools a session may use. No push, no gh, no web: the fixture has no remote
# and the tasks need none.
ALLOWED_TOOLS = (
    "Read Edit Write Glob Grep Skill Agent "
    "Bash(python3:*) Bash(bash:*) Bash(git status:*) Bash(git diff:*) Bash(git log:*) Bash(git add:*) "
    "Bash(git commit:*) Bash(git show:*) Bash(mktemp:*) Bash(printf:*) Bash(cat:*) Bash(rm -f:*) Bash(ls:*)"
)
DISALLOWED_TOOLS = "Bash(git push:*) Bash(gh:*) WebFetch WebSearch"
# Planning numbers for --estimate, from the routing-level run (opus, cache warm)
# and Jev prepare usage. Session cost is a guess per complexity, not a measure.
EST_SESSION_USD = {"low": 0.8, "high": 3.0}
EST_GRADE_USD = 0.06
EST_JEV_TOKENS_PER_D_SESSION = 3_000  # prepare ~1k + intent alignment ~2k


def load_tasks() -> list[dict]:
    return [t for t in json.loads(TASKS.read_text(encoding="utf-8"))["tasks"] if t.get("e2e")]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _sha(path: Path) -> str | None:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


def install_matches() -> list[str]:
    """Files whose installed copy differs from this checkout (empty = sessions test this branch)."""
    home = Path.home() / ".claude"
    pairs = [
        (REPO / "skills" / "meta" / "d" / "SKILL.md", home / "skills" / "d" / "SKILL.md"),
        (REPO / "scripts" / "d_gate.py", home / "scripts" / "d_gate.py"),
        (REPO / "scripts" / "build-dispatch.py", home / "scripts" / "build-dispatch.py"),
    ]
    return [str(installed) for ours, installed in pairs if _sha(ours) != _sha(installed)]


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True)


def make_workdir(task: dict, base: Path) -> Path:
    work = base / "repo"
    shutil.copytree(FIXTURE, work)
    _git(work, "init", "-q", "-b", "main")
    _git(work, "-c", "user.email=eval@localhost", "-c", "user.name=eval", "add", "-A")
    _git(work, "-c", "user.email=eval@localhost", "-c", "user.name=eval", "commit", "-q", "-m", "fixture")
    setup = task.get("setup")
    if setup:
        _git(work, "checkout", "-q", "-b", setup["branch"])
        for rel, text in setup["write"].items():
            (work / rel).write_text(text, encoding="utf-8")
        _git(work, "-c", "user.email=eval@localhost", "-c", "user.name=eval", "add", "-A")
        _git(work, "-c", "user.email=eval@localhost", "-c", "user.name=eval", "commit", "-q", "-m", setup["message"])
    return work


def run_session(router: str, request: str, work: Path, env: dict, model: str) -> dict:
    cmd = [
        "claude",
        "-p",
        f"/{router} {request}",
        "--model",
        model,
        "--output-format",
        "stream-json",
        "--verbose",
        "--permission-mode",
        "acceptEdits",
        "--allowedTools",
        ALLOWED_TOOLS,
        "--disallowedTools",
        DISALLOWED_TOOLS,
    ]
    events: list[dict] = []
    started = time.monotonic()
    proc = subprocess.Popen(cmd, cwd=work, env=env, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)

    def _kill_on_timeout() -> None:
        try:
            if proc.poll() is None:
                proc.kill()
        except OSError:
            pass

    timer = threading.Timer(SESSION_TIMEOUT_S, _kill_on_timeout)
    timer.daemon = True
    timer.start()
    try:
        assert proc.stdout is not None
        for line in proc.stdout:
            try:
                events.append({"t": _now(), "e": json.loads(line)})
            except ValueError:
                continue
            if time.monotonic() - started > SESSION_TIMEOUT_S:
                proc.kill()
                break
        proc.wait(timeout=60)
    finally:
        timer.cancel()
        if proc.poll() is None:
            proc.kill()
    return {"events": events, "seconds": round(time.monotonic() - started, 1), "exit": proc.returncode}


def tool_uses(events: list[dict]) -> list[dict]:
    """Every tool_use block in assistant messages, in order, with its event time."""
    out = []
    for item in events:
        msg = item["e"].get("message") if item["e"].get("type") == "assistant" else None
        for block in (msg or {}).get("content") or []:
            if isinstance(block, dict) and block.get("type") == "tool_use":
                out.append({"t": item["t"], "name": block.get("name"), "input": block.get("input") or {}})
    return out


def final_result(events: list[dict]) -> dict:
    for item in reversed(events):
        if item["e"].get("type") == "result":
            return item["e"]
    return {}


def check_acceptance(task: dict, work: Path, reply: str) -> list[dict]:
    results = []
    for check in task.get("acceptance") or []:
        if "reply_regex" in check:
            ok = re.search(check["reply_regex"], reply or "") is not None
            results.append({"check": check, "ok": ok})
            continue
        # Commands come from the checked-in tasks.json, never from session output.
        proc = subprocess.run(
            ["bash", "-c", check["cmd"]], cwd=work, capture_output=True, text=True, timeout=300, check=False
        )
        ok = True
        if "expect_exit" in check:
            ok = proc.returncode == check["expect_exit"]
        if ok and "expect_regex" in check:
            ok = re.search(check["expect_regex"], proc.stdout.strip(), re.M) is not None
        results.append({"check": check, "ok": ok, "exit": proc.returncode, "stdout": proc.stdout[-400:]})
    return results


GRADE_PROMPT = """Grade the final answer of an AI coding session against each rubric criterion.
Return ONLY a JSON object {"criteria": [{"criterion": "...", "pass": true|false, "why": "<one short sentence>"}]}.

Task request:
%s

Rubric:
%s

Files changed (git diff --stat against the fixture commit):
%s

Final answer:
<answer>
%s
</answer>
"""


def grade(task: dict, reply: str, diffstat: str, model: str, cwd: Path) -> dict:
    rubric = "\n".join(f"- {c}" for c in task.get("rubric") or [])
    prompt = GRADE_PROMPT % (task["request"], rubric, diffstat or "(none)", (reply or "")[:20000])
    proc = subprocess.run(
        ["claude", "-p", "--model", model, "--tools", "", "--output-format", "json"],
        input=prompt,
        capture_output=True,
        text=True,
        cwd=cwd,
        timeout=600,
        check=False,
    )
    try:
        outer = json.loads(proc.stdout)
        text = outer.get("result") or ""
        parsed = json.loads(re.search(r"\{.*\}", text, re.S).group(0))
        crit = parsed.get("criteria") or []
        return {
            "criteria": crit,
            "passed": sum(1 for c in crit if c.get("pass") is True),
            "total": len(task.get("rubric") or []),
            "cost_usd": float(outer.get("total_cost_usd") or 0.0),
        }
    except (ValueError, AttributeError):
        return {"criteria": [], "passed": 0, "total": len(task.get("rubric") or []), "error": proc.stdout[-300:]}


def _evaluate_jev_completion(
    task_request: str,
    reply: str,
    acceptance: list[dict],
    diffstat: str,
    *,
    router: str | None = None,
    case_id: str | None = None,
    model: str | None = None,
) -> dict:
    """Fail-open Jev task_completion classification with objective acceptance evidence."""
    try:
        import jev_eval_classifiers

        acc_passed = sum(1 for c in acceptance if isinstance(c, dict) and c.get("ok") is True)
        acc_total = len(acceptance)
        evidence: dict[str, object] = {
            "acceptance_passed": acc_passed,
            "acceptance_total": acc_total,
        }
        if diffstat:
            evidence["diffstat"] = diffstat
        return jev_eval_classifiers.evaluate_turn(
            user_request=task_request,
            assistant_response=reply,
            execution_evidence=evidence,
            include_completion=True,
            include_sentiment=False,
            eval_source="golden-e2e",
            case_id=case_id,
            router=router,
            agent_model=model,
        )
    except Exception as exc:
        return {
            "available": False,
            "status": "error",
            "source": "unavailable",
            "model": None,
            "questions_version": "eval-outcomes-v1",
            "task_completion": {
                "label": "unknown",
                "raw_choice": None,
                "settled": False,
                "uncertain": True,
                "objective_veto": False,
                "reason": "jev_unavailable_or_unknown",
            },
            "user_sentiment": None,
            "latency_ms": None,
            "usage": None,
            "transport_retry": None,
            "reason": f"{type(exc).__name__}: {str(exc)[:200]}",
        }


def run_one(task: dict, router: str, run: int, out_dir: Path, model: str, grader: str) -> dict:
    base = Path(tempfile.mkdtemp(prefix=f"golden-e2e-{task['id']}-{router}-{run}-"))
    try:
        work = make_workdir(task, base)
        env = dict(os.environ)
        env.pop("CLAUDECODE", None)
        env["CLAUDE_LEARNING_DIR"] = str(base / "learning")
        env["VEXJOY_D_RECEIPT_DIR"] = str(base / "receipts")
        started = _now()
        session = run_session(router, task["request"], work, env, model)
        uses = tool_uses(session["events"])
        result = final_result(session["events"])
        reply = result.get("result") or ""
        diffstat = subprocess.run(
            ["git", "diff", "--stat", "HEAD"], cwd=work, capture_output=True, text=True, check=False
        ).stdout
        acceptance = check_acceptance(task, work, reply)
        row = {
            "id": task["id"],
            "router": router,
            "run": run,
            "started": started,
            "ended": _now(),
            "seconds": session["seconds"],
            "exit": session["exit"],
            "cost_usd": result.get("total_cost_usd"),
            "num_turns": result.get("num_turns"),
            "skill_calls": [{"t": u["t"], "skill": u["input"].get("skill")} for u in uses if u["name"] == "Skill"],
            "agent_calls": [
                {"t": u["t"], "subagent_type": u["input"].get("subagent_type"), "model": u["input"].get("model")}
                for u in uses
                if u["name"] in ("Agent", "Task")
            ],
            "expected_skills": task.get("skill") or [],
            "acceptance": acceptance,
            "grade": grade(task, reply, diffstat, grader, base),
            "diffstat": diffstat[:1500],
            "jev_completion": _evaluate_jev_completion(
                task["request"],
                reply,
                acceptance,
                diffstat,
                router=router,
                case_id=task["id"],
                model=model,
            ),
            "reply": reply[:8000],
        }
        called = {str(c["skill"] or "").split(":")[-1] for c in row["skill_calls"]}
        row["skill_loaded"] = bool(called & set(task.get("skill") or [])) if task.get("skill") else None
        (out_dir / "events").mkdir(exist_ok=True)
        route_events = base / "learning" / "route-events.jsonl"
        if route_events.is_file():  # the session's own routing telemetry, kept for router-metrics.py
            shutil.copyfile(route_events, out_dir / "events" / f"{task['id']}-{router}-{run}.route-events.jsonl")
        (out_dir / "events" / f"{task['id']}-{router}-{run}.jsonl").write_text(
            "\n".join(json.dumps(e) for e in session["events"]), encoding="utf-8"
        )
        return row
    finally:
        shutil.rmtree(base, ignore_errors=True)


def _summarize_jev_completion(rs: list[dict]) -> dict:
    counts = {"complete": 0, "partial": 0, "failed": 0, "unknown": 0}
    uncertain = 0
    objective_vetoes = 0
    for r in rs:
        jc = r.get("jev_completion")
        tc = jc.get("task_completion") if isinstance(jc, dict) else None
        if isinstance(tc, dict):
            label = str(tc.get("label") or "unknown")
            counts[label if label in counts else "unknown"] += 1
            if tc.get("uncertain"):
                uncertain += 1
            if tc.get("objective_veto"):
                objective_vetoes += 1
        else:
            counts["unknown"] += 1
    judged = counts["complete"] + counts["partial"] + counts["failed"]
    return {
        "counts": counts,
        "judged": judged,
        "complete_rate": round(counts["complete"] / judged, 4) if judged else None,
        "uncertain": uncertain,
        "objective_vetoes": objective_vetoes,
    }


def summarize(rows: list[dict]) -> dict:
    out = {}
    for router in ROUTERS:
        rs = [r for r in rows if r["router"] == router]
        if not rs:
            continue
        # A worker's Skill calls are not in the parent stream, so a dispatching
        # session's skill load is a lower bound: report the two groups apart.
        main_only = [r["skill_loaded"] for r in rs if r["skill_loaded"] is not None and not r["agent_calls"]]
        dispatching = [r["skill_loaded"] for r in rs if r["skill_loaded"] is not None and r["agent_calls"]]
        out[router] = {
            "sessions": len(rs),
            "skill_loaded_main_only_sessions": f"{sum(main_only)}/{len(main_only)}",
            "skill_loaded_dispatching_sessions_lower_bound": f"{sum(dispatching)}/{len(dispatching)}",
            "acceptance_all_pass": sum(all(c["ok"] for c in r["acceptance"]) for r in rs),
            "rubric_passed": f"{sum(r['grade']['passed'] for r in rs)}/{sum(r['grade']['total'] for r in rs)}",
            "dispatching_sessions": sum(1 for r in rs if r["agent_calls"]),
            "agent_calls": sum(len(r["agent_calls"]) for r in rs),
            "cost_usd": round(sum(r.get("cost_usd") or 0 for r in rs), 2),
            "median_seconds": sorted(r["seconds"] for r in rs)[len(rs) // 2],
            "jev_completion": _summarize_jev_completion(rs),
        }
    return out


def _all_tasks_by_id() -> dict[str, dict]:
    return {t["id"]: t for t in json.loads(TASKS.read_text(encoding="utf-8"))["tasks"]}


def rescore_rows(
    rows: list[dict],
    *,
    tasks_by_id: dict[str, dict] | None = None,
    estimate_only: bool = False,
    pause_seconds: float | None = None,
) -> dict:
    """Offline Jev rescore (or token budget estimate) for existing ``rows.json`` entries."""
    import jev_eval_classifiers
    import jev_limits

    task_map = tasks_by_id if tasks_by_id is not None else _all_tasks_by_id()
    payloads: list[dict] = []
    for row in rows:
        task = task_map.get(str(row.get("id") or ""))
        req = str(row.get("request") or (task.get("request") if task else "") or f"Complete task {row.get('id')}")
        acc = row.get("acceptance") if isinstance(row.get("acceptance"), list) else []
        ev: dict[str, object] = {
            "acceptance_passed": sum(1 for c in acc if isinstance(c, dict) and c.get("ok") is True),
            "acceptance_total": len(acc),
        }
        if isinstance(row.get("diffstat"), str) and row["diffstat"].strip():
            ev["diffstat"] = row["diffstat"]
        payloads.append(
            jev_eval_classifiers.build_payload(
                user_request=req,
                assistant_response=str(row.get("reply") or ""),
                execution_evidence=ev,
                include_completion=True,
                include_sentiment=False,
            )
        )

    sizes = [jev_limits.request_tokens(p["state"], p["questions"])["total"] for p in payloads]
    total_tokens = sum(sizes)
    avg_tokens = (total_tokens + len(sizes) - 1) // len(sizes) if sizes else 0
    rec_pause = max(_MIN_RESCORE_PAUSE_S, round(avg_tokens / _SAFE_TOKENS_PER_SECOND, 4)) if sizes else 0.0
    budget = {
        "rows": len(rows),
        "total_tokens": total_tokens,
        "avg_tokens_per_call": avg_tokens,
        "max_request_tokens": max(sizes) if sizes else 0,
        "recommended_pause_seconds": rec_pause,
    }
    if estimate_only:
        return {"budget": budget}

    effective_pause = max(0.0, float(pause_seconds)) if pause_seconds is not None else rec_pause
    rescored: list[dict] = []
    for idx, row in enumerate(rows):
        if idx > 0 and effective_pause > 0:
            time.sleep(effective_pause)
        task = task_map.get(str(row.get("id") or ""))
        req = str(row.get("request") or (task.get("request") if task else "") or f"Complete task {row.get('id')}")
        acc = row.get("acceptance") if isinstance(row.get("acceptance"), list) else []
        diffstat = str(row.get("diffstat") or "")
        updated = dict(row)
        updated["jev_completion"] = _evaluate_jev_completion(
            req,
            str(row.get("reply") or ""),
            acc,
            diffstat,
            router=row.get("router"),
            case_id=row.get("id"),
            model=row.get("model"),
        )
        rescored.append(updated)
    return {"rows": rescored, "summary": summarize(rescored), "budget": budget}


def estimate(runs: int) -> dict:
    sessions = len(load_tasks()) * len(ROUTERS) * runs
    d_sessions = len(load_tasks()) * runs
    return {
        "sessions": sessions,
        "session_usd_range": [
            round(sessions * EST_SESSION_USD["low"], 2),
            round(sessions * EST_SESSION_USD["high"], 2),
        ],
        "grading_usd": round(sessions * EST_GRADE_USD, 2),
        "jev_tokens": d_sessions * EST_JEV_TOKENS_PER_D_SESSION,
        "wall_clock_minutes_at_4_parallel": [round(sessions * 3 / 4), round(sessions * 10 / 4)],
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out-dir", type=Path)
    ap.add_argument("--runs", type=int, default=2)
    ap.add_argument("--model", default="opus")
    ap.add_argument("--grader", default="opus")
    ap.add_argument("--workers", type=int, default=2, help="parallel sessions (max 4)")
    ap.add_argument("--only", default="")
    ap.add_argument("--launch", action="store_true", help="required: start real sessions")
    ap.add_argument("--allow-install-mismatch", action="store_true")
    ap.add_argument("--estimate", action="store_true", help="print the cost estimate and exit")
    ap.add_argument("--rescore", type=Path, default=None, help="offline Jev rescore of an existing rows.json")
    ap.add_argument("--out", type=Path, default=None, help="output file path for --rescore")
    args = ap.parse_args(argv)
    if args.rescore is not None:
        rows = json.loads(args.rescore.read_text(encoding="utf-8"))
        if not isinstance(rows, list):
            ap.error("--rescore input must be a JSON list of rows")
        if args.estimate:
            est = rescore_rows(rows, estimate_only=True)
            print(json.dumps(est["budget"], indent=1))
            return 0
        rescored = rescore_rows(rows, estimate_only=False)
        if args.out is not None:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(json.dumps(rescored["rows"], indent=1), encoding="utf-8")
        print(
            json.dumps(
                {
                    "summary": rescored["summary"],
                    "budget": rescored["budget"],
                    "rows_count": len(rescored["rows"]),
                },
                indent=1,
            )
        )
        return 0
    if args.estimate:
        print(json.dumps(estimate(args.runs), indent=1))
        return 0
    if not args.launch or not args.out_dir:
        ap.error("--out-dir and --launch are required to start sessions (see --estimate first)")
    mismatched = install_matches()
    if mismatched and not args.allow_install_mismatch:
        print("installed copies differ from this checkout; install this branch first:\n  " + "\n  ".join(mismatched))
        return 2
    if args.out_dir.exists() and any(args.out_dir.iterdir()):
        ap.error(f"{args.out_dir} is not empty; give each run a fresh directory")
    args.out_dir.mkdir(parents=True, exist_ok=True)
    tasks = load_tasks()
    if args.only:
        tasks = [t for t in tasks if t["id"] in set(args.only.split(","))]
    jobs = [(t, r, n) for n in range(1, args.runs + 1) for t in tasks for r in ROUTERS]
    with ThreadPoolExecutor(max_workers=max(1, min(4, args.workers))) as pool:
        rows = list(pool.map(lambda j: run_one(j[0], j[1], j[2], args.out_dir, args.model, args.grader), jobs))
    (args.out_dir / "rows.json").write_text(json.dumps(rows, indent=1), encoding="utf-8")
    summary = summarize(rows)
    (args.out_dir / "summary.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    print(json.dumps(summary, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
