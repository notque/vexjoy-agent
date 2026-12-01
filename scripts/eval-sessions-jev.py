#!/usr/bin/env python3
"""Offline session transcript and JSONL dataset evaluator using Jev classifiers.

Supports three input modes:
1. ``--input <path.jsonl|path.json>``: labeled or unlabeled turn dataset.
2. ``--claude-dir <dir>`` (default ``~/.claude/projects``): Claude Code JSONL transcripts.
3. ``--agy-dir <dir>`` (default ``~/.gemini/antigravity/brain``): Antigravity ``transcript.jsonl`` files.

Follows Jev production rules (Rule 7): small default split (``--limit 20``),
budget estimation (``--estimate``), serialized execution, and token-paced pauses.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import time
from pathlib import Path
from typing import Any

_SCRIPTS_DIR = Path(__file__).resolve().parent
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

import jev_eval_classifiers
import jev_limits

DEFAULT_LIMIT = 20
DEFAULT_CLAUDE_DIR = Path.home() / ".claude" / "projects"
DEFAULT_AGY_DIR = Path.home() / ".gemini" / "antigravity" / "brain"
SAFE_TOKENS_PER_SECOND = 62_500.0
MIN_PAUSE_SECONDS = 0.05


def _extract_text_blocks(content: Any) -> tuple[str, int, bool]:
    """Return ``(text, tool_error_count, is_tool_result_only)`` from Claude message content."""
    if isinstance(content, str):
        return content.strip(), 0, False
    if not isinstance(content, list):
        return "", 0, False

    texts: list[str] = []
    tool_errors = 0
    saw_tool_result = False
    for block in content:
        if isinstance(block, str):
            if block.strip():
                texts.append(block.strip())
            continue
        if not isinstance(block, dict):
            continue
        btype = block.get("type")
        if btype == "text":
            text = str(block.get("text") or "").strip()
            if text:
                texts.append(text)
        elif btype == "tool_result":
            saw_tool_result = True
            if block.get("is_error") is True:
                tool_errors += 1
    joined = "\n".join(texts).strip()
    return joined, tool_errors, (saw_tool_result and not joined)


def parse_claude_transcript(path: Path) -> list[dict[str, Any]]:
    """Parse one Claude Code session JSONL file into turn records."""
    turns: list[dict[str, Any]] = []
    current_request: str | None = None
    current_responses: list[str] = []
    current_tool_errors = 0
    current_model: str | None = None
    session_id = path.stem

    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []

    def _flush(followup: str | None) -> None:
        nonlocal current_request, current_responses, current_tool_errors
        if current_request and current_responses:
            idx = len(turns) + 1
            turns.append(
                {
                    "case_id": f"{session_id}:turn-{idx}",
                    "session_id": session_id,
                    "router": None,
                    "agent_model": current_model,
                    "user_request": current_request,
                    "assistant_response": "\n\n".join(current_responses),
                    "user_followup": followup,
                    "execution_evidence": {"tool_error_count": current_tool_errors},
                }
            )
        current_request = None
        current_responses = []
        current_tool_errors = 0

    for raw_line in lines:
        raw_line = raw_line.strip()
        if not raw_line:
            continue
        try:
            row = json.loads(raw_line)
        except json.JSONDecodeError:
            continue
        if not isinstance(row, dict):
            continue
        if isinstance(row.get("sessionId"), str) and row["sessionId"].strip():
            session_id = row["sessionId"].strip()
        row_type = row.get("type")
        if row_type not in ("user", "assistant"):
            continue
        message = row.get("message")
        if not isinstance(message, dict):
            continue
        role = message.get("role") or row_type
        text, errs, tool_only = _extract_text_blocks(message.get("content"))
        if role == "user":
            current_tool_errors += errs
            if tool_only or not text:
                continue
            if current_request is not None:
                _flush(text)
            current_request = text
            current_responses = []
            current_tool_errors = 0
        elif role == "assistant":
            model = message.get("model")
            if isinstance(model, str) and model.strip():
                current_model = model.strip()
            if text and current_request is not None:
                current_responses.append(text)

    _flush(None)
    return turns


def parse_agy_transcript(path: Path) -> list[dict[str, Any]]:
    """Parse one Antigravity ``transcript.jsonl`` file into turn records."""
    turns: list[dict[str, Any]] = []
    current_request: str | None = None
    current_responses: list[str] = []
    current_tool_errors = 0
    current_model: str | None = None

    # Layout is usually <brain>/<conv_id>/.system_generated/logs/transcript.jsonl
    session_id = path.stem
    if path.parent.name == "logs" and path.parent.parent.name == ".system_generated":
        session_id = path.parent.parent.parent.name

    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []

    def _flush(followup: str | None) -> None:
        nonlocal current_request, current_responses, current_tool_errors
        if current_request and current_responses:
            idx = len(turns) + 1
            turns.append(
                {
                    "case_id": f"{session_id}:turn-{idx}",
                    "session_id": session_id,
                    "router": None,
                    "agent_model": current_model,
                    "user_request": current_request,
                    "assistant_response": "\n\n".join(current_responses),
                    "user_followup": followup,
                    "execution_evidence": {"tool_error_count": current_tool_errors},
                }
            )
        current_request = None
        current_responses = []
        current_tool_errors = 0

    for raw_line in lines:
        raw_line = raw_line.strip()
        if not raw_line:
            continue
        try:
            row = json.loads(raw_line)
        except json.JSONDecodeError:
            continue
        if not isinstance(row, dict):
            continue
        step_type = str(row.get("type") or "").upper()
        status = str(row.get("status") or "").upper()
        content = row.get("content")
        text = content.strip() if isinstance(content, str) else ""

        if step_type in ("USER_INPUT", "USER"):
            if not text:
                continue
            if current_request is not None:
                _flush(text)
            current_request = text
            current_responses = []
            current_tool_errors = 0
        elif step_type in ("PLANNER_RESPONSE", "ASSISTANT"):
            model = row.get("model")
            if isinstance(model, str) and model.strip():
                current_model = model.strip()
            if text and current_request is not None:
                current_responses.append(text)
        elif step_type == "GENERIC" or row.get("is_error") is True:
            if status in ("ERROR", "FAILED") or row.get("is_error") is True:
                current_tool_errors += 1

    _flush(None)
    return turns


def load_dataset_turns(path: Path) -> list[dict[str, Any]]:
    """Load labeled or unlabeled turns from a JSONL file or JSON list/object."""
    raw = path.read_text(encoding="utf-8")
    if path.suffix.lower() == ".json":
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            for key in ("cases", "turns", "rows"):
                if isinstance(parsed.get(key), list):
                    parsed = parsed[key]
                    break
        if not isinstance(parsed, list):
            raise ValueError(f"{path} must contain a JSON list or an object with a cases/turns/rows list")
        return [item for item in parsed if isinstance(item, dict)]

    items: list[dict[str, Any]] = []
    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        obj = json.loads(line)
        if isinstance(obj, dict):
            items.append(obj)
    return items


def _sorted_by_mtime_desc(paths: list[Path]) -> list[Path]:
    def _mtime(p: Path) -> float:
        try:
            return p.stat().st_mtime
        except OSError:
            return 0.0

    return sorted(paths, key=_mtime, reverse=True)


def load_claude_turns(claude_dir: Path, *, limit: int | None = None) -> list[dict[str, Any]]:
    """Collect turns from Claude Code session JSONL files under ``claude_dir``."""
    if not claude_dir.is_dir():
        return []
    files = _sorted_by_mtime_desc([p for p in claude_dir.rglob("*.jsonl") if p.is_file()])
    collected: list[dict[str, Any]] = []
    for fpath in files:
        collected.extend(parse_claude_transcript(fpath))
        if limit is not None and len(collected) >= limit:
            return collected[:limit]
    return collected


def load_agy_turns(agy_dir: Path, *, limit: int | None = None) -> list[dict[str, Any]]:
    """Collect turns from Antigravity ``transcript.jsonl`` files under ``agy_dir``."""
    if not agy_dir.is_dir():
        return []
    files = list(agy_dir.glob("*/.system_generated/logs/transcript.jsonl"))
    if not files:
        files = [p for p in agy_dir.rglob("transcript.jsonl") if p.is_file()]
    collected: list[dict[str, Any]] = []
    for fpath in _sorted_by_mtime_desc(files):
        collected.extend(parse_agy_transcript(fpath))
        if limit is not None and len(collected) >= limit:
            return collected[:limit]
    return collected


def _turn_payload(turn: dict[str, Any]) -> dict[str, Any]:
    req = turn.get("user_request")
    resp = turn.get("assistant_response")
    fol = turn.get("user_followup")
    ev = turn.get("execution_evidence") if isinstance(turn.get("execution_evidence"), dict) else None
    include_completion = bool(str(req or "").strip() and str(resp or "").strip())
    include_sentiment = bool(str(fol or "").strip())
    return jev_eval_classifiers.build_payload(
        user_request=req,
        assistant_response=resp,
        execution_evidence=ev,
        user_followup=fol,
        include_completion=include_completion,
        include_sentiment=include_sentiment,
    )


def estimate_eval_budget(turns: list[dict[str, Any]]) -> dict[str, Any]:
    """Estimate token budget and pacing for evaluating ``turns`` without calling Jev."""
    requests: list[dict[str, Any]] = []
    for turn in turns:
        payload = _turn_payload(turn)
        if payload["questions"]:
            requests.append(payload)

    if not requests:
        return {
            "turns": len(turns),
            "requests": 0,
            "total_tokens": 0,
            "avg_tokens_per_call": 0,
            "max_request_tokens": 0,
            "recommended_pause_seconds": MIN_PAUSE_SECONDS,
            "estimated_wall_seconds": 0.0,
            "verdict": "ok",
            "findings": [],
        }

    sizes = [jev_limits.request_tokens(r["state"], r["questions"])["total"] for r in requests]
    total_tokens = sum(sizes)
    avg_tokens = math.ceil(total_tokens / len(requests))
    max_tokens = max(sizes)
    recommended_pause = max(MIN_PAUSE_SECONDS, round(avg_tokens / SAFE_TOKENS_PER_SECOND, 4))
    sample_check = jev_limits.check_run([requests[0]], concurrency=1, eval_cases=len(requests))
    estimated_wall = round(len(requests) * (jev_limits.TYPICAL_LATENCY_S + recommended_pause), 2)
    return {
        "turns": len(turns),
        "requests": len(requests),
        "total_tokens": total_tokens,
        "avg_tokens_per_call": avg_tokens,
        "max_request_tokens": max_tokens,
        "recommended_pause_seconds": recommended_pause,
        "estimated_wall_seconds": estimated_wall,
        "verdict": sample_check["verdict"],
        "findings": sample_check["findings"],
    }


def summarize_eval_results(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Pure aggregation over evaluated turn rows."""
    completion_dist = {label: 0 for label in (*jev_eval_classifiers.TASK_COMPLETION_LABELS, "unknown")}
    sentiment_dist = {label: 0 for label in (*jev_eval_classifiers.USER_SENTIMENT_LABELS, "unknown")}
    completion_uncertain = 0
    sentiment_uncertain = 0
    objective_vetoes = 0
    available_count = 0
    error_count = 0

    comp_gold_total = 0
    comp_gold_correct = 0
    sent_gold_total = 0
    sent_gold_correct = 0

    for row in rows:
        receipt = row.get("evaluation") if isinstance(row.get("evaluation"), dict) else row
        if receipt.get("available"):
            available_count += 1
        if receipt.get("status") == "error":
            error_count += 1

        tc = receipt.get("task_completion")
        if isinstance(tc, dict):
            label = str(tc.get("label") or "unknown")
            completion_dist[label if label in completion_dist else "unknown"] += 1
            if tc.get("uncertain"):
                completion_uncertain += 1
            if tc.get("objective_veto"):
                objective_vetoes += 1
            expected_c = row.get("expected_completion")
            if isinstance(expected_c, str) and expected_c:
                comp_gold_total += 1
                if label == expected_c:
                    comp_gold_correct += 1

        us = receipt.get("user_sentiment")
        if isinstance(us, dict):
            label = str(us.get("label") or "unknown")
            sentiment_dist[label if label in sentiment_dist else "unknown"] += 1
            if us.get("uncertain"):
                sentiment_uncertain += 1
            expected_s = row.get("expected_sentiment")
            if isinstance(expected_s, str) and expected_s:
                sent_gold_total += 1
                if label == expected_s:
                    sent_gold_correct += 1

    return {
        "total": len(rows),
        "available_count": available_count,
        "error_count": error_count,
        "completion_distribution": completion_dist,
        "sentiment_distribution": sentiment_dist,
        "completion_uncertain_count": completion_uncertain,
        "sentiment_uncertain_count": sentiment_uncertain,
        "objective_veto_count": objective_vetoes,
        "completion_accuracy": (
            {
                "correct": comp_gold_correct,
                "total": comp_gold_total,
                "rate": round(comp_gold_correct / comp_gold_total, 4),
            }
            if comp_gold_total > 0
            else None
        ),
        "sentiment_accuracy": (
            {
                "correct": sent_gold_correct,
                "total": sent_gold_total,
                "rate": round(sent_gold_correct / sent_gold_total, 4),
            }
            if sent_gold_total > 0
            else None
        ),
    }


def evaluate_turns(
    turns: list[dict[str, Any]],
    *,
    timeout: float = jev_eval_classifiers.DEFAULT_TIMEOUT,
    pause_seconds: float | None = None,
    persist: bool = False,
    eval_source: str = "eval-sessions",
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Run serialized, token-paced Jev evaluation across ``turns``."""
    budget = estimate_eval_budget(turns)
    effective_pause = (
        max(0.0, float(pause_seconds))
        if pause_seconds is not None
        else max(MIN_PAUSE_SECONDS, float(budget["recommended_pause_seconds"]))
    )

    evaluated: list[dict[str, Any]] = []
    for idx, turn in enumerate(turns):
        if idx > 0 and effective_pause > 0:
            time.sleep(effective_pause)
        receipt = jev_eval_classifiers.evaluate_turn(
            user_request=turn.get("user_request"),
            assistant_response=turn.get("assistant_response"),
            execution_evidence=turn.get("execution_evidence")
            if isinstance(turn.get("execution_evidence"), dict)
            else None,
            user_followup=turn.get("user_followup"),
            timeout=timeout,
            eval_source=eval_source,
            session_id=turn.get("session_id"),
            case_id=turn.get("case_id"),
            router=turn.get("router"),
            agent_model=turn.get("agent_model"),
            persist=persist,
        )
        row: dict[str, Any] = {
            "case_id": turn.get("case_id"),
            "session_id": turn.get("session_id"),
            "router": turn.get("router"),
            "agent_model": turn.get("agent_model"),
            "evaluation": receipt,
        }
        if turn.get("expected_completion") is not None:
            row["expected_completion"] = turn.get("expected_completion")
        if turn.get("expected_sentiment") is not None:
            row["expected_sentiment"] = turn.get("expected_sentiment")
        evaluated.append(row)

    return evaluated, budget


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Evaluate sessions or JSONL datasets with Jev outcome classifiers.")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--input", type=Path, default=None, help="JSONL or JSON dataset of turns")
    source.add_argument(
        "--claude-dir",
        type=Path,
        nargs="?",
        const=DEFAULT_CLAUDE_DIR,
        default=None,
        help=f"Claude Code session directory (default: {DEFAULT_CLAUDE_DIR})",
    )
    source.add_argument(
        "--agy-dir",
        type=Path,
        nargs="?",
        const=DEFAULT_AGY_DIR,
        default=None,
        help=f"Antigravity brain directory (default: {DEFAULT_AGY_DIR})",
    )
    parser.add_argument(
        "--limit", type=int, default=DEFAULT_LIMIT, help=f"Max turns to evaluate (default: {DEFAULT_LIMIT})"
    )
    parser.add_argument("--estimate", action="store_true", help="Print token budget and pacing without calling Jev")
    parser.add_argument("--pause-seconds", type=float, default=None, help="Override pause between Jev calls")
    parser.add_argument("--timeout", type=float, default=jev_eval_classifiers.DEFAULT_TIMEOUT)
    parser.add_argument("--persist", action="store_true", help="Write privacy-bounded outcomes to learning.db")
    parser.add_argument("--out", type=Path, default=None, help="Write full JSON output to file")
    parser.add_argument("--json", action="store_true", help="Print JSON output to stdout")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    limit = max(0, args.limit) if args.limit is not None else DEFAULT_LIMIT

    if args.input is not None:
        turns = load_dataset_turns(args.input)[:limit]
        eval_source = "dataset"
    elif args.agy_dir is not None:
        turns = load_agy_turns(args.agy_dir, limit=limit)
        eval_source = "agy-transcript"
    else:
        claude_dir = args.claude_dir if args.claude_dir is not None else DEFAULT_CLAUDE_DIR
        turns = load_claude_turns(claude_dir, limit=limit)
        eval_source = "claude-transcript"

    if args.estimate:
        budget = estimate_eval_budget(turns)
        if args.out is not None:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(json.dumps(budget, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(budget, indent=2))
        return 0

    rows, budget = evaluate_turns(
        turns,
        timeout=args.timeout,
        pause_seconds=args.pause_seconds,
        persist=args.persist,
        eval_source=eval_source,
    )
    summary = summarize_eval_results(rows)
    report = {"summary": summary, "budget": budget, "rows": rows}
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(json.dumps({"summary": summary, "budget": budget}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
