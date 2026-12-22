---
description: "5-phase hook creation pipeline with performance gates."
user-invocable: false
allowed-tools:
  - Read
  - Bash
  - Glob
  - Grep
  - Agent
  - Edit
  - Write
routing:
  triggers:
    - create hook pipeline
    - new hook formal
    - hook with gates
  pairs_with:
    - toolkit
  complexity: Medium
  category: infrastructure
---

# Hook Development Pipeline

A hook runs on every matching event in every session, so a slow or broken one hurts all work. For event semantics and patterns, load `toolkit` and its `references/hook-development.md`; each worker loads it too.

### Phase 1: SPEC

Write these down before any code: event, target tools (matcher), action (inject context, block, record), blocking or advisory, whether it runs once per session, and the exact output.

### Phase 2: IMPLEMENT

- Use `hooks/lib/hook_utils.py`: `context_output(event_name, context)`, `empty_output(event_name)`, `user_message_output(...)`, `deny_tool_use(event_name, reason)`.
- Read stdin through `hooks/lib/stdin_timeout.py`.
- Import heavy modules lazily, after the early exits.
- Exit 0 on every internal error. A crash must not block the session.
- Give a blocking hook a documented bypass, `<HOOK_NAME>_BYPASS`, through `hooks/lib/bypass.py`.

### Phase 3: TEST

```bash
python3 -m py_compile hooks/{name}.py
echo '{}' | python3 hooks/{name}.py; echo "exit $?"
echo 'invalid json' | python3 hooks/{name}.py; echo "exit $?"
time python3 hooks/{name}.py < /dev/null
```

Add a test in `hooks/tests/` with a real event payload for the fire case and the silent case. **Gate:** both malformed inputs exit 0, and the measured time is under 50 ms. If it is slower, return to Phase 2.

### Phase 4: REGISTER

Deploy before you register: a registered hook whose file is missing or broken can block every prompt.

1. Run `python3 hooks/sync-to-user-claude.py`.
2. Run the deployed copy and check that it exits 0.
3. Add it to `.claude/settings.json`. `timeout` is in **seconds**: 5 or 10 for most hooks, up to 240 for SessionStart.

### Phase 5: DOCUMENT

The module docstring states the event, purpose, output, and bypass. Report the measured time and test results.
