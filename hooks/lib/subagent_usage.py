"""Token usage for one finished subagent, read from its transcript at SubagentStop.

Writes one ``telemetry_runs`` row per agent (topic ``subagent``) so token
spend is reportable per agent type and model. Lane transcripts reach hundreds
of megabytes and the hook has a few seconds, so the scan never parses whole
lines: it reads only assistant rows, slices out the ``usage`` object, and
counts each message id once (session JSONL repeats usage per content block).
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

SOURCE = "hook:routing-outcome-recorder"
TOPIC = "subagent"
# Skip transcripts above this size and record why; the scan reads every line.
MAX_TRANSCRIPT_BYTES = 400 * 1024 * 1024

_ASSISTANT = re.compile(rb'"type":\s?"assistant"')
_USAGE = re.compile(rb'"usage":\s?')
_MSG_ID = re.compile(rb'"id":\s?"(msg_[A-Za-z0-9_-]+)"')
_DECODER = json.JSONDecoder()


def scan_usage(path: Path) -> dict[str, int]:
    """Return summed token counts and turn count for one Claude Code transcript."""
    seen: set[bytes] = set()
    totals = {"input_tokens": 0, "output_tokens": 0, "cache_read_tokens": 0, "cache_write_tokens": 0}
    turns = 0
    with path.open("rb") as fh:
        for line in fh:
            if b'"usage"' not in line or not _ASSISTANT.search(line):
                continue
            matches = list(_USAGE.finditer(line))
            if not matches:
                continue
            last = matches[-1]
            m = _MSG_ID.search(line)
            if m:
                if m.group(1) in seen:
                    continue
                seen.add(m.group(1))
            try:
                usage, _ = _DECODER.raw_decode(line[last.end() :].decode("utf-8", "replace"))
            except ValueError:
                continue
            if not isinstance(usage, dict):
                continue
            turns += 1
            totals["input_tokens"] += _int(usage.get("input_tokens"))
            totals["output_tokens"] += _int(usage.get("output_tokens"))
            totals["cache_read_tokens"] += _int(usage.get("cache_read_input_tokens"))
            totals["cache_write_tokens"] += _int(usage.get("cache_creation_input_tokens"))
    totals["turn_count"] = turns
    return totals


def _int(value: Any) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def _meta(transcript: Path) -> dict[str, Any]:
    try:
        data = json.loads(transcript.with_suffix(".meta.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def record_subagent_usage(event: dict[str, Any], session_id: str) -> str:
    """Record one subagent's token usage. Returns a reason code for telemetry and tests."""
    agent_id = event.get("agent_id")
    raw_path = event.get("agent_transcript_path")
    if not isinstance(agent_id, str) or not agent_id:
        return "no_agent_id"
    if not isinstance(raw_path, str) or not raw_path:
        return "no_transcript_path"
    path = Path(raw_path).expanduser()
    try:
        size = path.stat().st_size
    except OSError:
        return "transcript_missing"
    if size > MAX_TRANSCRIPT_BYTES:
        return "transcript_too_large"

    from learning_db_v2 import get_connection, init_db, record_telemetry_run

    init_db()
    run_id = f"subagent:{agent_id}"
    with get_connection() as conn:
        if conn.execute("SELECT 1 FROM telemetry_runs WHERE run_id = ? LIMIT 1", (run_id,)).fetchone():
            return "already_recorded"

    usage = scan_usage(path)
    if not usage["turn_count"]:
        return "no_usage_rows"
    meta = _meta(path)
    agent_type = event.get("agent_type") or meta.get("agentType") or "unknown"
    model = meta.get("pickedEffortModel") or meta.get("model") or None
    prompt_side = usage["input_tokens"] + usage["cache_read_tokens"] + usage["cache_write_tokens"]
    total = prompt_side + usage["output_tokens"]
    record_telemetry_run(
        topic=TOPIC,
        key=f"{agent_type}:{meta.get('model') or 'unknown'}",
        run_id=run_id,
        source=SOURCE,
        session_id=session_id or None,
        model_id=model,
        token_count=total,
        turn_count=usage["turn_count"],
        input_tokens=usage["input_tokens"],
        output_tokens=usage["output_tokens"],
        cache_read_tokens=usage["cache_read_tokens"],
        cache_read_ratio=round(usage["cache_read_tokens"] / prompt_side, 4) if prompt_side else None,
        runtime="claude-code",
    )
    return "recorded"
