---
name: d
version: "4.0.0"
description: "Intent check, then /do: checks that the restated request matches what the user asked, then runs /do's graph loop. Don't invoke inside an active worker subagent."
user-invocable: true
argument-hint: "[request]"
allowed-tools:
  - Read
  - Bash
  - Grep
  - Glob
  - Skill
  - Agent
routing:
  triggers:
    - "jev router"
    - "route with jev"
    - "use the d router"
  not_for: "Requests that name another router or skill directly; /d checks intent, then hands the request to /do."
  category: meta-tooling
---

# /d - Intent check, then /do

`/d` checks that you understood the request, then runs `/do`. It has no routing or execution rules of its own.

## 1. Check intent

Do this first, on every request, before you pick a skill, open a run, or change a file.

Restate the request in one or two sentences: the outcome, and each deliverable it names or directly requires.

- Copy every limit ("only", "at most"), exclusion ("don't touch"), required method, and permission in the user's words.
- Add nothing the user did not ask for: no extra tests, docs, cleanup, refactors, or follow-up work.
- If the message asks for no work (a comment, a correction, an opinion), say that. Do not turn it into a task.
- Resolve words like "it" and "that" from the conversation. If you read a word as a typo, say how you read it.

```bash
SDIR="${HOME}/.claude/scripts"; for d in .gemini .hermes .factory .codex .reasonix; do [ -d "$SDIR" ] || SDIR="${HOME}/$d/scripts"; done
REQUEST_FILE=$(mktemp); cat > "$REQUEST_FILE" << 'REQUEST_END'
{user_request}
REQUEST_END
INTENT_FILE=$(mktemp); cat > "$INTENT_FILE" << 'INTENT_END'
{restated_intent}
INTENT_END
python3 "$SDIR/jev-intent-align.py" --request-file "$REQUEST_FILE" --proposed-intent-file "$INTENT_FILE" --json-compact
```

Show the user the result before any work:

```
Intent (/d): [restated intent]
Check: [aligned | review | unavailable | error] [issues, if any]
```

| Result | Do |
|---|---|
| `aligned` | Go to step 2. |
| `clarification_needed` | Ask one short question that names the ambiguity. Stop until the user answers. |
| `review` | Correct the restated intent and run the check once more. Keep what remains for `task_spec.gaps`. |
| `review`, only because the message leans on the conversation ("do the same for X") | The check sees the message alone. Do not rewrite a correct intent. Put what the word refers to in `task_spec.gaps`, for example `"the same" = the rounding fix from the last task`. |
| `unavailable` or `error` | Say the check did not run, and go on. |

A message that asks for no work ends here: answer it. A `review` for "no actionable outcome" is then correct.

## 2. Run /do

Load the `do` skill and follow it from its first step for the request and the checked intent. It picks the skill, opens
the graph run, and finishes it. In the JSON you give to `build-dispatch.py`, for the main thread and for each worker:

- add `"router": "d"`
- set `task_spec.request_verbatim` to the user's message, without the `/d`
- set `task_spec.intent` to the restated intent, exactly as checked
- after a `review`, set `task_spec.gaps` to the issues that are left
- after a clarification, keep the same request and intent, and set `task_spec.clarification` to the user's answer

With `"router": "d"`, the script refuses to open the run until a check exists for that exact request and intent.

If the intent changes during the work, run step 1 again before you go on.

## Load when needed

| When | Load |
|---|---|
| You change or evaluate `/d` | `SPEC.md`, `EVAL.md` |
| You compare `/do` and `/d` in telemetry | `references/router-metrics.md` |
