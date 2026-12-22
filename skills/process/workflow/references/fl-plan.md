# Feature plan phase

Turn the design into a wave-ordered task list. Phase 2 of design > **plan** >
implement > validate > release. This phase writes no code.

## Phase 0: PRIME

1. Read the repository AGENTS.md.
2. Check state; the current phase must be `plan` with `design` complete:
   ```bash
   python3 ~/.claude/scripts/feature-state.py status FEATURE
   ```
3. Read `.feature/state/design/*-FEATURE.md`. No design document: stop and run
   the design phase.
4. Load plan context:
   ```bash
   python3 ~/.claude/scripts/feature-state.py context-read FEATURE L1 --phase plan
   ```

Use `feature-state.py` for every state change; never edit state files.

## Phase 1: EXECUTE

Group tasks into waves. Wave N finishes before wave N+1 starts. Size each task
at 2-5 minutes of agent work. Each task uses this shape:

```markdown
# Implementation Plan: [Feature Name]

## Success Criteria
1. [Observable behavior, not a task: "Users can reset a password by email link"]

## Wave 1 (no dependencies)
### T1: [Task title]
- **Skill**: programming
- **Dependencies**: none
- **Duration**: 3 min
- **Files**: /absolute/path/to/file.go
- **Operations**: [specific changes]
- **Verification**: `go build ./...` exits 0
- **Parallel-safe**: true (no file conflicts with T2)
```

- **Parallel-safe** is false when two tasks in a wave touch the same file. Add
  an order between them. Two parallel writers corrupt a shared file.
- **Skill** names the domain skill the worker loads; map in
  `project-coordinator/agent-capability-map.md`. Every worker is a fresh
  `general-purpose` agent. Later phases do not override the assignment.
- A worker sees only its task text. State the exact change; never write "as
  discussed", or a bare "ensure", "handle", or "improve".

## Phase 2: VALIDATE

Check the gate; exit code 2 means a person must approve:
```bash
python3 ~/.claude/scripts/feature-state.py gate FEATURE plan.plan-approval
```

- Map every requirement in the design to at least one task. An uncovered
  requirement blocks approval unless it is deferred with a follow-up reference.
- Every task has a skill, absolute paths, and a runnable verification command.

## Phase 3: CHECKPOINT

```bash
echo "PLAN_CONTENT" | python3 ~/.claude/scripts/feature-state.py checkpoint FEATURE plan
python3 ~/.claude/scripts/feature-state.py advance FEATURE
```

Next: the implement phase.
