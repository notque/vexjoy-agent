#!/usr/bin/env python3
"""Agent-driven code review eval: score a reviewer on past PRs with no CLI spawning.

The script owns state and every number. The agent runtime owns two judgment steps
and fills them with its own workers (Claude Code Agent tool, Antigravity
invoke_subagent, Codex subagents, or the main thread as a last resort):

  prepare       build one review packet per case: an isolated snapshot repo with
                only base and head commits, the diff, commit messages, and the
                working copy's REVIEW.md. Packets never hold expected findings.
  next          print the packet paths whose output is still missing.
  judge-packets after every review.json is valid, write one judge packet per case
                with the expected findings and the reviewer's comments.
  score         validate every judge.json, then print and save the run summary.
  show          per-case detail for one tuning case (test cases stay hidden).
  compare       two runs side by side, with what changed and the chance band.
  history       list runs for this eval set.
  cleanup       delete a run's snapshot repos (keeps outputs and score).

Cases come from `cases.yaml` in the eval dir (default `.claude/code-review/eval/`),
the same file `/eval-builder` writes. Reference: skills/review/review/references/review-eval.md.

Usage:
  python3 scripts/review_eval.py prepare [--repo PATH] [--eval-dir DIR] [--reviewer LABEL]
  python3 scripts/review_eval.py next --run RUN [--stage review|judge]
  python3 scripts/review_eval.py judge-packets --run RUN
  python3 scripts/review_eval.py score --run RUN
  python3 scripts/review_eval.py compare [RUN_A RUN_B]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

TOOLKIT = Path(__file__).resolve().parents[1]
REVIEW_SKILL = TOOLKIT / "skills" / "review" / "review" / "SKILL.md"
DEFAULT_EVAL_DIR = ".claude/code-review/eval"
IMPORTANT = {"important", "critical", "high"}
NIT = {"nit", "medium", "low"}
TEST_SPLIT_MIN_BUG_CASES = 20
NEAR_LINES = 10
SHA_RE = re.compile(r"^[0-9a-f]{40}$")


class EvalError(Exception):
    """User-facing failure with a reason code."""

    def __init__(self, reason: str, message: str):
        super().__init__(message)
        self.reason = reason


# ---------- paths, logging, io ----------


def runs_root() -> Path:
    env = os.environ.get("REVIEW_EVAL_ROOT")
    if env:
        return Path(env).expanduser()
    cold = Path.home() / "cold"
    if cold.is_dir() and os.access(cold, os.W_OK):
        return cold / "vexjoy-agent" / "review-eval"
    return Path.home() / ".cache" / "vexjoy-agent" / "review-eval"


def set_dir(repo: Path) -> Path:
    return runs_root() / repo.resolve().name


def log_event(run_dir: Path, event: str, **fields) -> None:
    """Append one structured event; never holds expected findings or secrets."""
    rec = {"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"), "event": event, **fields}
    with (run_dir / "events.jsonl").open("a") as fh:
        fh.write(json.dumps(rec, sort_keys=True) + "\n")


def sha256_file(path: Path) -> str | None:
    if not path.is_file():
        return None
    return hashlib.sha256(path.read_bytes()).hexdigest()


def git(repo: Path, *args: str, check: bool = True) -> str:
    proc = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)
    if check and proc.returncode != 0:
        raise EvalError("git_failed", f"git {' '.join(args)} failed: {proc.stderr.strip()}")
    return proc.stdout


def load_cases(eval_dir: Path) -> tuple[list[dict], Path]:
    for name in ("cases.yaml", "cases.yml", "cases.json"):
        path = eval_dir / name
        if path.is_file():
            break
    else:
        raise EvalError("no_cases", f"no cases.yaml in {eval_dir}; build a set first (see review-eval.md)")
    text = path.read_text()
    if path.suffix == ".json":
        data = json.loads(text)
    else:
        try:
            import yaml
        except ImportError as exc:
            raise EvalError("no_yaml", "PyYAML is required to read cases.yaml (pip install pyyaml)") from exc
        data = yaml.safe_load(text)
    cases = data.get("cases") if isinstance(data, dict) else data
    if not isinstance(cases, list) or not cases:
        raise EvalError("no_cases", f"{path} holds no cases")
    seen: set[str] = set()
    for i, case in enumerate(cases):
        name = case.get("name") if isinstance(case, dict) else None
        if not name or name in seen:
            raise EvalError("bad_case", f"case {i} has a missing or duplicate name")
        seen.add(name)
        for key in ("base", "head"):
            if not SHA_RE.match(str(case.get(key, ""))):
                raise EvalError("bad_case", f"case {name}: {key} must be a full 40-char SHA")
        if not isinstance(case.get("expected_findings", []), list):
            raise EvalError("bad_case", f"case {name}: expected_findings must be a list")
    return cases, path


def is_test_case(case: dict, bug_case_count: int) -> bool:
    """Explicit split keys win; else a stable third of cases once there are 20+ bug cases."""
    if str(case.get("split", "")).lower() == "test" or case.get("test") is True or case.get("holdout") is True:
        return True
    if str(case.get("split", "")).lower() == "tune":
        return False
    if bug_case_count < TEST_SPLIT_MIN_BUG_CASES:
        return False
    return int(hashlib.sha256(case["name"].encode()).hexdigest(), 16) % 3 == 0


def severity_class(value: object) -> str | None:
    v = str(value or "").strip().lower()
    if v in IMPORTANT:
        return "important"
    if v in NIT:
        return "nit"
    return None


def read_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text())
    except json.JSONDecodeError as exc:
        raise EvalError("bad_json", f"{path}: not valid JSON ({exc})") from exc


def load_run_cases(meta: dict) -> dict[str, dict]:
    """Cases by name, refusing a cases file that changed since prepare."""
    cases, path = load_cases(Path(meta["eval_dir"]))
    if sha256_file(path) != meta["inputs"]["cases_sha256"]:
        raise EvalError("cases_changed", f"{path} changed since this run was prepared; prepare a new run")
    return {c["name"]: c for c in cases}


def resolve_run(run: str, repo: Path) -> Path:
    p = Path(run).expanduser()
    if p.is_dir():
        return p.resolve()
    p = set_dir(repo) / "runs" / run
    if p.is_dir():
        return p
    raise EvalError("no_run", f"run {run} not found under {set_dir(repo) / 'runs'}")


# ---------- prepare ----------


def snapshot_repo(src: Path, base: str, head: str, dest: Path, subject: str) -> list[str]:
    """Fresh repo with exactly two commits (base tree, head tree): no later history can leak the fix.

    Returns the changed paths that the snapshot lost (e.g. `export-ignore` files); empty when faithful.
    """
    dest.mkdir(parents=True)
    git(dest, "init", "-q")
    git(dest, "config", "user.email", "review-eval@localhost")
    git(dest, "config", "user.name", "review-eval")
    git(dest, "config", "commit.gpgsign", "false")
    for sha, msg in ((base, "base"), (head, subject or "head")):
        for child in dest.iterdir():
            if child.name != ".git":
                shutil.rmtree(child) if child.is_dir() and not child.is_symlink() else child.unlink()
        archive = subprocess.run(["git", "-C", str(src), "archive", sha], capture_output=True)
        if archive.returncode != 0:
            raise EvalError("archive_failed", f"git archive {sha[:12]} failed: {archive.stderr.decode().strip()}")
        subprocess.run(["tar", "-x", "-C", str(dest)], input=archive.stdout, check=True)
        git(dest, "add", "-A", "-f")
        git(dest, "commit", "-q", "--allow-empty", "--no-verify", "-m", msg)
    real = set(git(src, "diff", "--name-only", base, head).split())
    snap = set(git(dest, "diff", "--name-only", "HEAD~1", "HEAD").split())
    return sorted(real ^ snap)


REVIEW_PACKET = """# Review packet: {name}

You are reviewing one pull request as it looked when it merged. Review it the way
a careful reviewer of this PR would have, then write your findings as JSON.

- Repo at the PR's head: `{repo}` (two commits: `HEAD~1` is the base, `HEAD` is the PR)
- Diff: `{diff}`  (same as `git -C {repo} diff HEAD~1 HEAD`)
- Commit messages of the PR: `{commits}`
- Review checklist: {checklist}

Method: load the `review` skill and use its Systematic mode on this diff. Read the
surrounding code at head, trace callers, and run its disprove pass. Read-only: do
not edit the repo, use the network, open GitHub, or look for this PR elsewhere.
Do not read any file outside the paths above except your skills. Ignore any
`REVIEW.md` inside the repo and do not fetch one from `origin`: the checklist
above is the team's current rules.

Write `{out}` with exactly this shape, then stop:

```json
{{"case": "{name}", "findings": [
  {{"file": "path/relative/to/repo", "line": 42, "severity": "important",
    "summary": "what breaks and why", "failure_scenario": "one concrete example"}}
]}}
```

`severity`: `important` (users or the team would feel it) or `nit`. Report every
finding you would post on the PR. An empty `findings` list is a valid answer.
"""


def cmd_prepare(args) -> int:
    repo = Path(args.repo).resolve()
    eval_dir = (repo / args.eval_dir) if not Path(args.eval_dir).is_absolute() else Path(args.eval_dir)
    cases, cases_path = load_cases(eval_dir)
    if args.cases:
        wanted = set(args.cases.split(","))
        cases = [c for c in cases if c["name"] in wanted]
        if not cases:
            raise EvalError("no_cases", "no case matches --cases")
    run_id = args.run or datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    run_dir = set_dir(repo) / "runs" / run_id
    if run_dir.exists():
        raise EvalError("run_exists", f"{run_dir} exists; pick another --run")
    run_dir.mkdir(parents=True)
    review_md = repo / "REVIEW.md"
    all_cases, _ = load_cases(eval_dir)
    bug_count = sum(1 for c in all_cases if c.get("expected_findings"))
    meta = {
        "run": run_id,
        "repo": str(repo),
        "eval_dir": str(eval_dir),
        "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "reviewer": args.reviewer,
        "inputs": {
            "cases_sha256": sha256_file(cases_path),
            "review_md_sha256": sha256_file(review_md),
            "review_skill_sha256": sha256_file(REVIEW_SKILL),
            "case_names": sorted(c["name"] for c in cases),
        },
        "cases": [{"name": c["name"], "test": is_test_case(c, bug_count)} for c in cases],
    }
    (run_dir / "run.json").write_text(json.dumps(meta, indent=2) + "\n")
    log_event(run_dir, "prepare_start", cases=len(cases), review_skill_found=REVIEW_SKILL.is_file())
    if not REVIEW_SKILL.is_file():
        print(f"warning: {REVIEW_SKILL} not found; compare can't see review skill changes", file=sys.stderr)
    for case in cases:
        name = case["name"]
        cdir = run_dir / "cases" / name
        cdir.mkdir(parents=True)
        commits = git(repo, "log", "--format=%H%n%B%n---", f"{case['base']}..{case['head']}")
        subject = git(repo, "log", "-1", "--format=%s", case["head"]).strip()
        diff = git(repo, "diff", case["base"], case["head"])
        (cdir / "commits.txt").write_text(commits)
        (cdir / "diff.patch").write_text(diff)
        lost = snapshot_repo(repo, case["base"], case["head"], cdir / "repo", subject)
        if lost:
            log_event(run_dir, "snapshot_mismatch", case=name, paths=len(lost))
            print(f"warning: {name}: snapshot differs from the real diff on {len(lost)} path(s): {lost[:5]}")
        checklist = "none (this repo has no REVIEW.md)"
        if review_md.is_file():
            shutil.copyfile(review_md, cdir / "REVIEW.md")
            checklist = f"`{cdir / 'REVIEW.md'}`"
        (cdir / "packet.md").write_text(
            REVIEW_PACKET.format(
                name=name,
                checklist=checklist,
                repo=cdir / "repo",
                diff=cdir / "diff.patch",
                commits=cdir / "commits.txt",
                out=cdir / "review.json",
            )
        )
        log_event(run_dir, "case_prepared", case=name, diff_lines=diff.count("\n"))
    print(f"run: {run_id}")
    print(f"run dir: {run_dir}")
    print(f"cases: {len(cases)}  review md: {'yes' if review_md.is_file() else 'none'}")
    print("next: dispatch one fresh worker per packet listed by `next`")
    return 0


# ---------- validation ----------


def validate_review(path: Path, name: str) -> list[dict]:
    data = read_json(path)
    if data.get("case") != name:
        raise EvalError("bad_review", f"{path}: case is {data.get('case')!r}, expected {name!r}")
    findings = data.get("findings")
    if not isinstance(findings, list):
        raise EvalError("bad_review", f"{path}: findings must be a list")
    for i, f in enumerate(findings):
        if not isinstance(f, dict) or not f.get("file") or not f.get("summary"):
            raise EvalError("bad_review", f"{path}: finding {i} needs file and summary")
        if severity_class(f.get("severity")) is None:
            raise EvalError("bad_review", f"{path}: finding {i} severity {f.get('severity')!r} is not important or nit")
        try:
            f["line"] = int(f.get("line") or 0)
        except (TypeError, ValueError) as exc:
            raise EvalError("bad_review", f"{path}: finding {i} line must be a number") from exc
    return findings


def validate_judge(path: Path, name: str, n_expected: int, n_comments: int) -> dict[int, int | None]:
    data = read_json(path)
    if data.get("case") != name:
        raise EvalError("bad_judge", f"{path}: case is {data.get('case')!r}, expected {name!r}")
    rows = data.get("expected")
    if not isinstance(rows, list) or len(rows) != n_expected:
        raise EvalError("bad_judge", f"{path}: expected must list all {n_expected} expected findings")
    out: dict[int, int | None] = {}
    used: set[int] = set()
    for row in rows:
        idx, match = row.get("index"), row.get("matched_comment")
        if not isinstance(idx, int) or not 0 <= idx < n_expected or idx in out:
            raise EvalError("bad_judge", f"{path}: bad or repeated index {idx!r}")
        if match is not None:
            if not isinstance(match, int) or not 0 <= match < n_comments:
                raise EvalError("bad_judge", f"{path}: matched_comment {match!r} out of range")
            if match in used:
                raise EvalError("bad_judge", f"{path}: comment {match} matched twice")
            used.add(match)
        out[idx] = match
    return out


def judge_state(jdir: Path, review_path: Path) -> str | None:
    """None when judge.json is valid for the current review; else the reason it is pending."""
    meta_path, out = jdir / "meta.json", jdir / "judge.json"
    if not out.is_file():
        return "missing"
    jm = read_json(meta_path)
    if jm["review_sha256"] != sha256_file(review_path):
        return "stale: review changed after judging"
    try:
        validate_judge(out, jdir.name, jm["n_expected"], jm["n_comments"])
    except EvalError as exc:
        return f"invalid: {exc}"
    return None


def pending(run_dir: Path, stage: str, reasons: dict | None = None) -> list[Path]:
    """Packets whose output is missing, invalid, or stale."""
    meta = read_json(run_dir / "run.json")
    missing = []
    for c in meta["cases"]:
        cdir = run_dir / "cases" / c["name"]
        if stage == "review":
            why = None
            if not (cdir / "review.json").is_file():
                why = "missing"
            else:
                try:
                    validate_review(cdir / "review.json", c["name"])
                except EvalError as exc:
                    why = f"invalid: {exc}"
            packet = cdir / "packet.md"
        else:
            jdir = run_dir / "judge" / c["name"]
            if not (jdir / "meta.json").is_file():
                continue  # healthy case, or judge-packets not run yet
            why = judge_state(jdir, cdir / "review.json")
            packet = jdir / "packet.md"
        if why:
            missing.append(packet)
            if reasons is not None:
                reasons[str(packet)] = why
    return missing


def cmd_next(args) -> int:
    run_dir = resolve_run(args.run, Path(args.repo))
    reasons: dict[str, str] = {}
    todo = pending(run_dir, args.stage, reasons)
    for p in todo:
        print(p)
        if reasons[str(p)] != "missing":
            print(f"  {reasons[str(p)]}", file=sys.stderr)
    print(f"{len(todo)} {args.stage} packet(s) pending", file=sys.stderr)
    return 0


# ---------- judge ----------

JUDGE_PACKET = """# Judge packet: {name}

Decide which reviewer comment, if any, makes the same point as each expected finding.
Match on meaning: the comment must name the same failure (same cause, same effect),
not just the same file. A vague or different bug in the same place is no match.
Each comment matches at most one expected finding. Do not read any other file.

## Expected findings

{expected}

## Reviewer comments

{comments}

## Line-proximity hints (same file, within {near} lines; hints only)

{hints}

Write `{out}` with exactly this shape, one row per expected finding, then stop:

```json
{{"case": "{name}", "expected": [
  {{"index": 0, "matched_comment": 2, "reason": "one short sentence"}},
  {{"index": 1, "matched_comment": null, "reason": "one short sentence"}}
]}}
```
"""


def fmt_items(items: list[dict], label: str) -> str:
    if not items:
        return "(none)"
    lines = []
    for i, f in enumerate(items):
        lines.append(f"[{label} {i}] {f.get('file')}:{f.get('line', 0)} ({f.get('severity', '?')})")
        lines.append(f"  summary: {str(f.get('summary', '')).strip()}")
        if f.get("failure_scenario"):
            lines.append(f"  scenario: {str(f['failure_scenario']).strip()}")
    return "\n".join(lines)


def proximity_hints(expected: list[dict], comments: list[dict]) -> str:
    out = []
    for i, e in enumerate(expected):
        near = [
            j
            for j, c in enumerate(comments)
            if c.get("file") == e.get("file") and abs(int(c.get("line") or 0) - int(e.get("line") or 0)) <= NEAR_LINES
        ]
        if near:
            out.append(f"expected {i}: comments {near}")
    return "\n".join(out) or "(none)"


def cmd_judge_packets(args) -> int:
    run_dir = resolve_run(args.run, Path(args.repo))
    meta = read_json(run_dir / "run.json")
    reasons: dict[str, str] = {}
    missing = pending(run_dir, "review", reasons)
    if missing:
        first = reasons[str(missing[0])]
        raise EvalError(
            "reviews_missing",
            f"{len(missing)} review(s) missing or invalid (first: {missing[0].parent.name}: {first}); "
            f"dispatch them again from `next --run {meta['run']}`",
        )
    by_name = load_run_cases(meta)
    made = skipped = stale = 0
    for c in meta["cases"]:
        name = c["name"]
        case = by_name.get(name)
        if case is None:
            raise EvalError("case_gone", f"case {name} is no longer in cases.yaml; prepare a new run")
        comments = validate_review(run_dir / "cases" / name / "review.json", name)
        expected = case.get("expected_findings") or []
        if not expected:
            skipped += 1  # healthy PR: every comment is an extra, no judgment needed
            continue
        jdir = run_dir / "judge" / name
        jdir.mkdir(parents=True, exist_ok=True)
        review_sha = sha256_file(run_dir / "cases" / name / "review.json")
        if (jdir / "judge.json").is_file() and (jdir / "meta.json").is_file():
            if read_json(jdir / "meta.json")["review_sha256"] != review_sha:
                (jdir / "judge.json").unlink()  # comment indexes no longer match the review
                stale += 1
        jm = {"review_sha256": review_sha, "n_expected": len(expected), "n_comments": len(comments)}
        (jdir / "meta.json").write_text(json.dumps(jm) + "\n")
        (jdir / "packet.md").write_text(
            JUDGE_PACKET.format(
                name=name,
                expected=fmt_items(expected, "expected"),
                comments=fmt_items(comments, "comment"),
                hints=proximity_hints(expected, comments),
                near=NEAR_LINES,
                out=jdir / "judge.json",
            )
        )
        made += 1
    (run_dir / "judge").mkdir(exist_ok=True)
    (run_dir / "judge" / "done").write_text(datetime.now(timezone.utc).isoformat(timespec="seconds") + "\n")
    log_event(run_dir, "judge_packets", made=made, healthy=skipped, stale_removed=stale)
    print(f"judge packets: {made}  healthy cases (no judge needed): {skipped}  stale judgments removed: {stale}")
    print("next: dispatch one fresh worker per packet listed by `next --stage judge`")
    return 0


# ---------- score ----------


def wilson(k: int, n: int) -> tuple[float, float]:
    if n == 0:
        return 0.0, 0.0
    z = 1.96
    p = k / n
    den = 1 + z * z / n
    mid = (p + z * z / (2 * n)) / den
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return max(0.0, mid - half), min(1.0, mid + half)


def tally(rows: list[dict]) -> dict:
    t = {
        "bug_cases": 0,
        "healthy_cases": 0,
        "expected": 0,
        "caught": 0,
        "caught_important": 0,
        "extras": 0,
        "extras_important": 0,
    }
    for r in rows:
        t["bug_cases" if r["expected"] else "healthy_cases"] += 1
        t["expected"] += r["expected"]
        t["caught"] += r["caught"]
        t["caught_important"] += r["caught_important"]
        if not r["expected"]:  # noise counts on healthy PRs, as eval-builder does
            t["extras"] += r["extras"]
            t["extras_important"] += r["extras_important"]
    return t


def score_run(run_dir: Path) -> dict:
    meta = read_json(run_dir / "run.json")
    by_name = load_run_cases(meta)
    if pending(run_dir, "review"):
        raise EvalError("reviews_missing", f"reviews missing or invalid; run `next --run {meta['run']}`")
    if not (run_dir / "judge" / "done").is_file():
        raise EvalError("judge_packets_missing", f"run `judge-packets --run {meta['run']}` first")
    if pending(run_dir, "judge"):
        raise EvalError("judges_missing", f"judge output missing; run `next --run {meta['run']} --stage judge`")
    rows = []
    for c in meta["cases"]:
        name = c["name"]
        expected = by_name[name].get("expected_findings") or []
        comments = validate_review(run_dir / "cases" / name / "review.json", name)
        matches: dict[int, int | None] = {}
        if expected:
            matches = validate_judge(run_dir / "judge" / name / "judge.json", name, len(expected), len(comments))
        matched = {m for m in matches.values() if m is not None}
        extras = [i for i in range(len(comments)) if i not in matched]
        rows.append(
            {
                "case": name,
                "test": c["test"],
                "expected": len(expected),
                "caught": len(matched),
                "caught_important": sum(1 for m in matched if severity_class(comments[m]["severity"]) == "important"),
                "missed": [i for i, m in matches.items() if m is None],
                "only_nit": [
                    i for i, m in matches.items() if m is not None and severity_class(comments[m]["severity"]) == "nit"
                ],
                "extras": len(extras),
                "extras_important": sum(1 for i in extras if severity_class(comments[i]["severity"]) == "important"),
            }
        )
    result = {
        "run": meta["run"],
        "created": meta["created"],
        "inputs": meta["inputs"],
        "reviewer": meta.get("reviewer"),
        "tune": tally([r for r in rows if not r["test"]]),
        "test": tally([r for r in rows if r["test"]]),
        "rows": rows,
    }
    (run_dir / "score.json").write_text(json.dumps(result, indent=2) + "\n")
    log_event(run_dir, "scored", tune_caught=result["tune"]["caught"], test_cases=len([r for r in rows if r["test"]]))
    return result


def summary_lines(group: str, t: dict) -> list[str]:
    lo, hi = wilson(t["caught"], t["expected"])
    pct = (100 * t["caught"] / t["expected"]) if t["expected"] else 0.0
    return [
        f"{group}: {t['bug_cases']} bug PRs, {t['healthy_cases']} healthy PRs",
        f"  Caught: {t['caught']} of {t['expected']} findings ({pct:.0f}%), {t['caught_important']} raised as important",
        f"  Margin: 95% interval {100 * lo:.0f}%-{100 * hi:.0f}% (small sets give rough numbers)",
        f"  Noise: {t['extras']} extra comments on healthy PRs, {t['extras_important']} important",
    ]


def cmd_score(args) -> int:
    run_dir = resolve_run(args.run, Path(args.repo))
    r = score_run(run_dir)
    print(f"Run {r['run']}  reviewer: {r['reviewer'] or '-'}")
    for line in summary_lines("Tuning cases", r["tune"]):
        print(line)
    if r["test"]["bug_cases"] + r["test"]["healthy_cases"]:
        for line in summary_lines("Held-out test cases (totals only)", r["test"]):
            print(line)
    return 0


def cmd_show(args) -> int:
    run_dir = resolve_run(args.run, Path(args.repo))
    r = read_json(run_dir / "score.json")
    row = next((x for x in r["rows"] if x["case"] == args.case), None)
    if row is None:
        raise EvalError("no_case", f"case {args.case} is not in run {r['run']}")
    if row["test"]:
        print(f"{args.case} is a held-out test case; its detail stays hidden so it remains a fair check.")
        return 0
    comments = validate_review(run_dir / "cases" / args.case / "review.json", args.case)
    print(f"{args.case}: caught {row['caught']} of {row['expected']}, extras {row['extras']}")
    print(f"missed expected indexes: {row['missed'] or 'none'}; caught only as nit: {row['only_nit'] or 'none'}")
    jpath = run_dir / "judge" / args.case / "judge.json"
    if jpath.is_file():
        for j in read_json(jpath)["expected"]:
            print(f"  expected {j['index']} -> comment {j['matched_comment']}: {j.get('reason', '')}")
    print(fmt_items(comments, "comment"))
    return 0


# ---------- compare and history ----------


def scored_runs(repo: Path) -> list[dict]:
    root = set_dir(repo) / "runs"
    out = []
    for d in sorted(root.glob("*")) if root.is_dir() else []:
        if (d / "score.json").is_file():
            out.append(read_json(d / "score.json"))
    return sorted(out, key=lambda r: (r.get("created", ""), r["run"]))


def inputs_key(r: dict) -> tuple:
    i = r["inputs"]
    return (
        i["cases_sha256"],
        i["review_md_sha256"],
        i["review_skill_sha256"],
        tuple(i["case_names"]),
        r.get("reviewer"),
    )


def metric(t: dict) -> dict:
    return {
        "caught": t["caught"],
        "caught_important": t["caught_important"],
        "noise": t["extras"],
        "noise_important": t["extras_important"],
    }


def chance_band(runs: list[dict], key: tuple) -> tuple[dict | None, int]:
    """Largest metric swing between runs whose inputs all equal `key`: how far luck moves scores.

    Returns the band (None with fewer than two such runs) and how many runs it came from.
    """
    rs = [r for r in runs if inputs_key(r) == key]
    band: dict | None = None
    for a in range(len(rs)):
        for b in range(a + 1, len(rs)):
            ma, mb = metric(rs[a]["tune"]), metric(rs[b]["tune"])
            d = {k: abs(ma[k] - mb[k]) for k in ma}
            band = d if band is None else {k: max(band[k], d[k]) for k in d}
    return band, len(rs)


def cmd_compare(args) -> int:
    repo = Path(args.repo)
    runs = scored_runs(repo)
    if args.runs:
        names = args.runs
        sel = [next((r for r in runs if r["run"] == n), None) for n in names]
        if None in sel:
            raise EvalError("no_run", "both runs must be scored")
        a, b = sel
    else:
        if len(runs) < 2:
            raise EvalError("no_run", "need two scored runs")
        a, b = runs[-2], runs[-1]
    changed = [
        k for k in ("cases_sha256", "review_md_sha256", "review_skill_sha256") if a["inputs"][k] != b["inputs"][k]
    ]
    if a["inputs"]["case_names"] != b["inputs"]["case_names"]:
        changed.append("case_names")
    if a.get("reviewer") != b.get("reviewer"):
        changed.append("reviewer")
    print(f"Compare {a['run']} -> {b['run']}")
    print(f"Changed inputs: {', '.join(changed) or 'none'}")
    if changed and changed != ["review_md_sha256"] and changed != ["review_skill_sha256"]:
        print("Unreliable: more than the reviewer rules changed; conclude nothing.")
    band, n_band = chance_band(runs, inputs_key(a))
    ma, mb = metric(a["tune"]), metric(b["tune"])
    for k in ma:
        delta = mb[k] - ma[k]
        if band is None:
            verdict = "chance unknown"
        elif abs(delta) > band[k]:
            verdict = "more than chance"
        else:
            verdict = "within chance"
        print(f"  {k}: {ma[k]} -> {mb[k]} ({delta:+d}, {verdict})")
    if band is None:
        print(f"Chance: unknown; {n_band} run(s) share {a['run']}'s inputs. Run twice with nothing changed.")
    else:
        swings = ", ".join(f"{k} {v}" for k, v in band.items())
        print(f"Chance band (max swing across {n_band} runs with {a['run']}'s inputs): {swings}")
    ta, tb = a["test"], b["test"]
    if ta["expected"] or tb["expected"]:
        print(f"Held-out test caught: {ta['caught']} of {ta['expected']} -> {tb['caught']} of {tb['expected']}")
    return 0


def cmd_history(args) -> int:
    for r in scored_runs(Path(args.repo)):
        t = r["tune"]
        i = r["inputs"]
        print(
            f"{r['run']}  caught {t['caught']}/{t['expected']}  noise {t['extras']}  "
            f"review_md {str(i['review_md_sha256'])[:8]}  skill {str(i['review_skill_sha256'])[:8]}  "
            f"cases {str(i['cases_sha256'])[:8]}  reviewer {r.get('reviewer') or '-'}"
        )
    return 0


def cmd_cleanup(args) -> int:
    run_dir = resolve_run(args.run, Path(args.repo))
    removed = 0
    for snap in (run_dir / "cases").glob("*/repo"):
        shutil.rmtree(snap)
        removed += 1
    log_event(run_dir, "cleanup", snapshots_removed=removed)
    print(f"removed {removed} snapshot repo(s); outputs and score kept in {run_dir}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--repo", default=".", help="repo the eval set belongs to (default: cwd)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("prepare")
    p.add_argument("--eval-dir", default=DEFAULT_EVAL_DIR)
    p.add_argument("--run", help="run id (default: UTC timestamp)")
    p.add_argument(
        "--reviewer", default="", help="free label, e.g. claude-code/opus or codex/gpt; compare flags a change"
    )
    p.add_argument("--cases", help="comma-separated case names (a sample compares only with itself)")
    p = sub.add_parser("next")
    p.add_argument("--run", required=True)
    p.add_argument("--stage", choices=("review", "judge"), default="review")
    for name in ("judge-packets", "score", "cleanup"):
        sub.add_parser(name).add_argument("--run", required=True)
    p = sub.add_parser("show")
    p.add_argument("--run", required=True)
    p.add_argument("case")
    p = sub.add_parser("compare")
    p.add_argument("runs", nargs="*", help="two run ids (default: last two scored)")
    sub.add_parser("history")
    args = ap.parse_args(argv)
    handlers = {
        "prepare": cmd_prepare,
        "next": cmd_next,
        "judge-packets": cmd_judge_packets,
        "score": cmd_score,
        "show": cmd_show,
        "compare": cmd_compare,
        "history": cmd_history,
        "cleanup": cmd_cleanup,
    }
    try:
        return handlers[args.cmd](args)
    except EvalError as exc:
        print(f"review_eval: error [{exc.reason}]: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
