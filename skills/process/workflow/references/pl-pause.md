# Pause work

Save what the next session cannot get from git: why this approach, what was
rejected, and the exact next action. Write both files at the project root every
time. Leave code and git state alone.

| File | Reader |
|---|---|
| `HANDOFF.json` | `pl-resume.md`, which detects and loads it |
| `.continue-here.md` | A person |

1. **Gather.** Branch, uncommitted files, recent commits, `task_plan.md`, and
   `.adr-session.json`. Search the modified files for
   `TODO|FIXME|PLACEHOLDER|TBD|XXX|HACK|stub|not yet implemented`. Each hit is a
   false completion: work that looks done and is not.
2. **Synthesize** `completed_tasks`, `remaining_tasks`, `decisions`
   (`{"decision": "reason"}`), `next_action` (file, function, and integration
   point; never "continue working"), and `context_notes` (rejected approaches,
   gotchas, assumptions).
3. **Draft ADRs** for decisions that constrain later work: a process rule, a
   contract between parts, or A chosen over B for a reason. A tip is not one.
   Write `adr/{N}-{slug}.md` with status Proposed, context, decision, and
   validation criteria. N is the highest numbered file in `adr/` plus one.
4. **Write** both files from `pl-pause-write-templates.md`. Omit `drafted_adrs`
   and `agent_outputs` when empty; do not write null or `[]`. When a parallel
   agent wave is in progress, that file's `agent_input_hash` rules decide which
   outputs resume can reuse.
5. **Warn** about uncommitted work and let the user decide on a commit. Commit
   the two handoff files only when `--commit` was given.
6. **Confirm** with counts, false completions, and the next action, unless
   `--quiet` was given.
