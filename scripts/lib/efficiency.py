"""Deterministic efficiency metrics from one agent transcript.

Reads a transcript as text and returns turn, tool-call, token, cache, and cost
numbers for A/B and eval rows. No model calls; stdlib only.

Formats:
  claude-code   Claude Code session JSONL (``~/.claude/projects/...``) and
                ``claude -p --output-format stream-json|json`` output.
  codex         Codex rollout JSONL (``~/.codex/sessions/...``).
  antigravity   Antigravity brain ``transcript.jsonl`` usage rows.

Every metric the transcript cannot supply is ``None`` with a reason in
``unknown``. A missing value is never coerced to 0, so averages keep their
true n.

Token fields use Anthropic semantics on every runtime: ``input_tokens`` is
fresh (uncached) input, and cache reads and writes are separate. Codex reports
cached input inside ``input_tokens``, so the parser subtracts it.

Metric definitions:
  turn_count            model generations (one per assistant API response)
  user_turn_count       human prompts that started work
  tool_call_count       tool calls the model issued
  total_tokens          input + cache_read + cache_write + output
  cache_read_ratio      cache_read / (input + cache_read + cache_write)
  cost_usd              only when the runtime reports it
  tokens_per_changed_file  total_tokens / changed_files when changed_files > 0
"""

from __future__ import annotations

import json
import statistics
from collections.abc import Iterable
from typing import Any

METRIC_FIELDS = (
    "turn_count",
    "user_turn_count",
    "tool_call_count",
    "input_tokens",
    "output_tokens",
    "cache_read_tokens",
    "cache_write_tokens",
    "total_tokens",
    "cache_read_ratio",
    "cost_usd",
    "changed_files",
    "tokens_per_changed_file",
)
RUNTIMES = ("claude-code", "codex", "antigravity")
CODEX_TOOL_TYPES = frozenset({"function_call", "custom_tool_call", "local_shell_call", "web_search_call"})

# Reason codes for metrics a transcript cannot supply.
R_NO_USAGE = "no_usage_rows"
R_NO_COST = "runtime_reported_no_cost"
R_NO_CHANGED = "changed_files_not_given"
R_ZERO_CHANGED = "no_changed_files"
R_NO_TOOLS = "format_has_no_tool_rows"
R_NO_USER = "format_has_no_user_rows"
R_UNKNOWN_FORMAT = "unrecognized_transcript_format"
R_EMPTY = "empty_transcript"


def _int(value: Any) -> int:
    if isinstance(value, bool):
        return 0
    if isinstance(value, (int, float)):
        return int(value)
    return 0


def _events(text: str) -> tuple[list[dict[str, Any]], int]:
    """Parse JSONL, or one JSON object or array (``claude -p --output-format json``)."""
    stripped = text.strip()
    if not stripped:
        return [], 0
    if stripped[0] in "[{" and "\n" not in stripped:
        try:
            whole = json.loads(stripped)
        except json.JSONDecodeError:
            whole = None
        if isinstance(whole, dict):
            return [whole], 0
        if isinstance(whole, list):
            return [e for e in whole if isinstance(e, dict)], sum(1 for e in whole if not isinstance(e, dict))
    events: list[dict[str, Any]] = []
    errors = 0
    for line in stripped.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            errors += 1
            continue
        if isinstance(obj, dict):
            events.append(obj)
        else:
            errors += 1
    return events, errors


def detect_runtime(events: list[dict[str, Any]]) -> str:
    """Name the transcript format, or ``unknown``."""
    for event in events[:200]:
        kind = event.get("type")
        if kind in {"session_meta", "event_msg", "response_item", "turn_context"}:
            return "codex"
        if kind in {"assistant", "user", "result"} or (kind == "system" and "subtype" in event):
            return "claude-code"
        if "model" in event and "input_tokens" in event and "step_index" in event:
            return "antigravity"
    for event in events[:200]:
        if "model" in event and ("input_tokens" in event or "output_tokens" in event):
            return "antigravity"
    return "unknown"


def _is_human_prompt(event: dict[str, Any]) -> bool:
    if event.get("type") != "user" or event.get("isMeta") or event.get("isSidechain"):
        return False
    message = event.get("message")
    if not isinstance(message, dict):
        return False
    content = message.get("content")
    if isinstance(content, str):
        return bool(content.strip())
    if isinstance(content, list):
        kinds = {block.get("type") for block in content if isinstance(block, dict)}
        return "tool_result" not in kinds and bool(kinds)
    return False


def _parse_claude(events: list[dict[str, Any]]) -> tuple[dict[str, Any], dict[str, str]]:
    usage_by_msg: dict[str, dict[str, Any]] = {}
    tool_ids: set[str] = set()
    anonymous_tools = 0
    user_turns = 0
    cost: float | None = None
    result_usage: dict[str, Any] | None = None
    result_turns: int | None = None
    for index, event in enumerate(events):
        kind = event.get("type")
        if kind == "result":
            raw_cost = event.get("total_cost_usd")
            if isinstance(raw_cost, (int, float)) and not isinstance(raw_cost, bool):
                cost = float(raw_cost)
            if isinstance(event.get("usage"), dict):
                result_usage = event["usage"]
            if isinstance(event.get("num_turns"), int):
                result_turns = event["num_turns"]
            continue
        if _is_human_prompt(event):
            user_turns += 1
            continue
        if kind != "assistant":
            continue
        message = event.get("message")
        if not isinstance(message, dict):
            continue
        # Session JSONL writes one row per content block, each repeating the
        # message usage: key by message id so a message counts once.
        msg_id = str(message.get("id") or f"anon:{index}")
        usage = message.get("usage")
        if isinstance(usage, dict):
            usage_by_msg[msg_id] = usage
        else:
            usage_by_msg.setdefault(msg_id, {})
        content = message.get("content")
        for block in content if isinstance(content, list) else []:
            if isinstance(block, dict) and block.get("type") == "tool_use":
                if block.get("id"):
                    tool_ids.add(str(block["id"]))
                else:
                    anonymous_tools += 1
    metrics: dict[str, Any] = {}
    unknown: dict[str, str] = {}
    with_usage = [u for u in usage_by_msg.values() if u]
    if with_usage:
        rows = with_usage
    elif result_usage:
        rows = [result_usage]
    else:
        rows = []
    if rows:
        metrics["input_tokens"] = sum(_int(u.get("input_tokens")) for u in rows)
        metrics["output_tokens"] = sum(_int(u.get("output_tokens")) for u in rows)
        metrics["cache_read_tokens"] = sum(_int(u.get("cache_read_input_tokens")) for u in rows)
        metrics["cache_write_tokens"] = sum(_int(u.get("cache_creation_input_tokens")) for u in rows)
    else:
        for name in ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens"):
            unknown[name] = R_NO_USAGE
    if usage_by_msg:
        metrics["turn_count"] = len(usage_by_msg)
    elif result_turns is not None:
        metrics["turn_count"] = result_turns
    else:
        unknown["turn_count"] = R_NO_USAGE
    if usage_by_msg or not result_usage:
        metrics["tool_call_count"] = len(tool_ids) + anonymous_tools
    else:
        unknown["tool_call_count"] = R_NO_TOOLS
    headless = any(e.get("type") == "system" and e.get("subtype") == "init" for e in events) or result_usage
    if user_turns:
        metrics["user_turn_count"] = user_turns
    elif headless:
        metrics["user_turn_count"] = 1  # `claude -p` streams omit the prompt: it is the one user turn
    elif any(e.get("type") == "user" for e in events):
        metrics["user_turn_count"] = 0
    else:
        unknown["user_turn_count"] = R_NO_USER
    if cost is not None:
        metrics["cost_usd"] = round(cost, 6)
    else:
        unknown["cost_usd"] = R_NO_COST
    return metrics, unknown


def _parse_codex(events: list[dict[str, Any]]) -> tuple[dict[str, Any], dict[str, str]]:
    last_total: dict[str, Any] | None = None
    totals_seen: set[Any] = set()
    tools = 0
    task_starts = 0
    user_messages = 0
    for event in events:
        raw_payload = event.get("payload")
        payload: dict[str, Any] = raw_payload if isinstance(raw_payload, dict) else {}
        kind = event.get("type")
        sub = payload.get("type")
        if kind == "event_msg" and sub == "token_count":
            raw_info = payload.get("info")
            info: dict[str, Any] = raw_info if isinstance(raw_info, dict) else {}
            total = info.get("total_token_usage")
            if isinstance(total, dict):
                last_total = total  # cumulative: the last row is the session total
                totals_seen.add(total.get("total_tokens"))
        elif kind == "response_item" and sub in CODEX_TOOL_TYPES:
            tools += 1
        elif kind == "event_msg" and sub == "task_started":
            task_starts += 1
        elif kind == "event_msg" and sub == "user_message":
            user_messages += 1
    metrics: dict[str, Any] = {"tool_call_count": tools}
    unknown: dict[str, str] = {}
    if last_total is not None:
        raw_input = _int(last_total.get("input_tokens"))
        cached = min(_int(last_total.get("cached_input_tokens")), raw_input)
        metrics["input_tokens"] = raw_input - cached
        metrics["cache_read_tokens"] = cached
        metrics["cache_write_tokens"] = _int(last_total.get("cache_write_input_tokens"))
        metrics["output_tokens"] = _int(last_total.get("output_tokens"))
        # A repeated token_count row carries the same cumulative total; count distinct totals.
        metrics["turn_count"] = len(totals_seen)
    else:
        for name in ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens", "turn_count"):
            unknown[name] = R_NO_USAGE
    metrics["user_turn_count"] = task_starts or user_messages
    unknown["cost_usd"] = R_NO_COST
    return metrics, unknown


def _parse_antigravity(events: list[dict[str, Any]]) -> tuple[dict[str, Any], dict[str, str]]:
    rows = [e for e in events if e.get("model") and ("input_tokens" in e or "output_tokens" in e)]
    metrics: dict[str, Any] = {}
    unknown: dict[str, str] = {
        "tool_call_count": R_NO_TOOLS,
        "user_turn_count": R_NO_USER,
        "cost_usd": R_NO_COST,
    }
    if rows:
        metrics["turn_count"] = len(rows)
        metrics["input_tokens"] = sum(_int(r.get("input_tokens")) for r in rows)
        metrics["output_tokens"] = sum(_int(r.get("output_tokens")) for r in rows)
        metrics["cache_read_tokens"] = sum(_int(r.get("cache_read_tokens")) for r in rows)
        metrics["cache_write_tokens"] = 0
    else:
        for name in ("turn_count", "input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens"):
            unknown[name] = R_NO_USAGE
    return metrics, unknown


_PARSERS = {"claude-code": _parse_claude, "codex": _parse_codex, "antigravity": _parse_antigravity}


def extract_text(text: str, runtime: str = "auto", changed_files: int | None = None) -> dict[str, Any]:
    """Return ``{"runtime", "metrics", "unknown", "events", "parse_errors"}`` for one transcript."""
    events, parse_errors = _events(text)
    detected = detect_runtime(events) if runtime == "auto" else runtime
    if not events:
        metrics: dict[str, Any] = {}
        unknown = dict.fromkeys(METRIC_FIELDS, R_EMPTY)
    elif detected not in _PARSERS:
        metrics = {}
        unknown = dict.fromkeys(METRIC_FIELDS, R_UNKNOWN_FORMAT)
    else:
        metrics, unknown = _PARSERS[detected](events)
        token_parts = ("input_tokens", "cache_read_tokens", "cache_write_tokens", "output_tokens")
        if all(metrics.get(name) is not None for name in token_parts):
            metrics["total_tokens"] = sum(metrics[name] for name in token_parts)
            prompt_side = metrics["input_tokens"] + metrics["cache_read_tokens"] + metrics["cache_write_tokens"]
            if prompt_side:
                metrics["cache_read_ratio"] = round(metrics["cache_read_tokens"] / prompt_side, 4)
            else:
                unknown["cache_read_ratio"] = R_NO_USAGE
        else:
            unknown.setdefault("total_tokens", R_NO_USAGE)
            unknown.setdefault("cache_read_ratio", R_NO_USAGE)
        _apply_changed_files(metrics, unknown, changed_files)
    full = {name: metrics.get(name) for name in METRIC_FIELDS}
    reasons = {name: unknown.get(name, R_NO_USAGE) for name in METRIC_FIELDS if full[name] is None}
    return {
        "runtime": detected if events else "unknown",
        "metrics": full,
        "unknown": reasons,
        "events": len(events),
        "parse_errors": parse_errors,
    }


def _apply_changed_files(metrics: dict[str, Any], unknown: dict[str, str], changed_files: int | None) -> None:
    if changed_files is None:
        unknown["changed_files"] = R_NO_CHANGED
        unknown["tokens_per_changed_file"] = R_NO_CHANGED
        return
    metrics["changed_files"] = int(changed_files)
    if changed_files <= 0:
        unknown["tokens_per_changed_file"] = R_ZERO_CHANGED
    elif metrics.get("total_tokens") is None:
        unknown["tokens_per_changed_file"] = R_NO_USAGE
    else:
        metrics["tokens_per_changed_file"] = round(metrics["total_tokens"] / changed_files, 1)


def count_porcelain_paths(status: str) -> int:
    """Changed paths in ``git status --porcelain`` output (tracked edits plus untracked files)."""
    return sum(1 for line in status.splitlines() if len(line) > 3 and line[2] == " ")


# ─── Arm comparison ──────────────────────────────────────────────────────────

COST_METRICS = ("total_tokens", "turn_count", "tool_call_count")
DEFAULT_COST_THRESHOLD = 0.10  # a 10% rise in tokens or turns counts as a cost increase


def _median(values: Iterable[float | int | None]) -> float | None:
    present = [v for v in values if v is not None]
    return float(statistics.median(present)) if present else None


def summarize_arm(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Pass rate and median cost metrics for one arm.

    Rows carry ``passed`` (a bool, or a 0-1 fraction for rubric-graded evals) and ``metrics``.
    """
    graded = [float(p) for r in rows if isinstance(p := r.get("passed"), (bool, int, float))]
    summary: dict[str, Any] = {
        "runs": len(rows),
        "graded": len(graded),
        "pass_rate": round(sum(graded) / len(graded), 4) if graded else None,
    }
    for name in (*COST_METRICS, "cache_read_ratio", "tokens_per_changed_file", "cost_usd"):
        values = [(r.get("metrics") or {}).get(name) for r in rows]
        summary[name] = _median(values)
        summary[f"{name}_n"] = sum(1 for v in values if v is not None)
    return summary


def _rel_delta(base: float | None, cand: float | None) -> float | None:
    if base is None or cand is None:
        return None
    if base == 0:
        return 0.0 if cand == 0 else None
    return round((cand - base) / base, 4)


def compare_arms(
    baseline: list[dict[str, Any]],
    candidate: list[dict[str, Any]],
    threshold: float = DEFAULT_COST_THRESHOLD,
) -> dict[str, Any]:
    """Judge a candidate against a baseline on pass rate and token/turn cost.

    Verdicts, first match wins:
      regressed              pass rate fell
      improved               pass rate rose
      cost_up_no_gain        pass rate flat and tokens or turns rose past the threshold
      cheaper                pass rate flat and tokens or turns fell past the threshold
      neutral                pass rate flat and cost within the threshold
      insufficient_data      either arm has no graded runs
    """
    base = summarize_arm(baseline)
    cand = summarize_arm(candidate)
    deltas = {name: _rel_delta(base[name], cand[name]) for name in COST_METRICS}
    pass_delta = (
        None
        if base["pass_rate"] is None or cand["pass_rate"] is None
        else round(cand["pass_rate"] - base["pass_rate"], 4)
    )
    cost_deltas = [deltas["total_tokens"], deltas["turn_count"]]
    if pass_delta is None:
        verdict = "insufficient_data"
    elif pass_delta < 0:
        verdict = "regressed"
    elif pass_delta > 0:
        verdict = "improved"
    elif any(d is not None and d > threshold for d in cost_deltas):
        verdict = "cost_up_no_gain"
    elif any(d is not None and d < -threshold for d in cost_deltas):
        verdict = "cheaper"
    else:
        verdict = "neutral"
    return {
        "baseline": base,
        "candidate": cand,
        "pass_rate_delta": pass_delta,
        "relative_deltas": deltas,
        "threshold": threshold,
        "verdict": verdict,
        "flag": verdict in {"regressed", "cost_up_no_gain"},
    }
