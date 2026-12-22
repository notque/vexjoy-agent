# Explanation traces: thin or missing data

The log is written by `hooks/routing-decision-recorder.py` and `hooks/routing-outcome-finalizer.py` through `hooks/lib/route_events.py`. Interpret the log; never edit it, and never fill a gap from memory.

```bash
LOG="${CLAUDE_LEARNING_DIR:-$HOME/.claude/learning}/route-events.jsonl"
```

## No log file

```bash
ls -la "$LOG"; echo "${CLAUDE_LEARNING_DIR:-<unset>}"
ls ~/.claude/hooks/ | grep -E "routing-(decision-recorder|outcome-finalizer)"
```

| Cause | Sign |
|---|---|
| No `/do`-routed dispatch recorded yet | The hooks are there, the file is not |
| Hook changes merged but not synced | The `grep` finds nothing: run `hooks/sync-to-user-claude.py` |
| Log is elsewhere | `CLAUDE_LEARNING_DIR` is set |

Tell the user the resolved path, the hook that writes it, and the cause.

## Other states

| State | Meaning | Response |
|---|---|---|
| No decision matches the question | The recorder skips dispatches without a `[do-route]` marker and all nested dispatches, because counting them would inflate the route-health denominator | Say so, and list the decisions the session does have |
| Outcomes but no decisions | The recorder is not synced, or the marker is malformed | Check the recorder as above |
| Decision without an outcome | The finalizer runs on the next user prompt and drops entries past its maximum pending age | Recent: `pending - not yet finalized`. Old: `never finalized` |
| Absent `gate_inputs_present`, `reason`, or `routing_relevant` | The line predates the field | "Not recorded then". Keep the entry and give the count |
| Unparseable line | Truncated append or manual edit | Skip that line, keep the rest, give the count |

## Health states

A `null` `health_at_decision` means two different things. Count the three states apart:

```bash
python3 - "$LOG" <<'EOF'
import collections, json, sys
c = collections.Counter()
for line in open(sys.argv[1]):
    try:
        e = json.loads(line)
    except ValueError:
        continue
    if e.get("type") != "decision":
        continue
    if e.get("health_at_decision") is not None:
        c["numeric"] += 1
    elif e.get("gate_inputs_present"):
        c["no weight row (new pair)"] += 1
    else:
        c["legacy, health not read"] += 1
print(dict(c))
EOF
```

"Legacy" on old lines is history. On recent lines it means the router stopped passing the `health=` token: report it against `skills/meta/do/SKILL.md`.
