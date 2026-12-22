---
description: "Safe 5-phase refactoring with test characterization and learning."
user-invocable: false
context: fork
allowed-tools:
  - Read
  - Edit
  - Write
  - Bash
  - Grep
  - Glob
success-criteria:
  - "Characterization tests pass before and after changes"
  - "Zero references to old names remaining in codebase"
  - "Full test suite passes after each incremental step"
  - "No behavioral changes (only structural improvements)"
  - "All import paths and cross-references updated"
  - "Refactoring pattern recorded in refactor-plan.md"
routing:
  triggers:
    - "refactor safely"
    - "rename symbol"
    - "extract function"
    - "refactor"
    - "simplify this"
    - "restructure code"
    - "reduce complexity"
    - "split this file"
    - "restructure"
    - "move to separate file"
  category: process
---

# Systematic Refactoring Pipeline

Change structure and keep behavior. Never mix a refactor with a bug fix or feature: record the bug and fix it separately.

## Architecture Handoff Intake

When architecture-deepening supplies an `Architecture Change Handoff` JSON path, validate it before reading any action-bearing field:

```bash
python3 scripts/handoff.py validate \
  --repo-root . \
  --handoff 'adr/handoffs/{handoff-name}.json' \
  --expected-skill workflow \
  --expected-pipeline systematic-refactoring
```

The consumer check resolves module, caller, decision-store, handoff, and consultation ADR paths against the repository and rejects traversal, controls, shell metacharacters, symlink escapes, stale ADR hashes, and unregistered ADRs. After it passes, use its module/caller scope as the refactor boundary, its current/proposed interface and migration as the target plan, and its success criteria as extra VERIFY gates. Stop on any mismatch; do not repair or reinterpret the handoff in this workflow.

## Phases

### Phase 1: CHARACTERIZE

Find every caller. Write tests that capture current behavior, bugs included. **Gate:** the tests pass on the unchanged code, and the count is above zero.

### Phase 2: PLAN

Write `refactor-plan.md`: the scope, ordered steps that each leave the tree working, and a rollback point per step. **Gate:** every caller from Phase 1 is assigned to a step.

### Phase 3: REFACTOR

Do one step, run the characterization tests, then continue. Revert a step that fails; do not patch forward. **Gate:** tests pass after every step.

### Phase 4: VERIFY

Run the full suite. Search for the old names in strings, configuration, docs, and dynamic lookups as well as in code. **Gate:** the suite passes, and no reference to an old name remains.

### Phase 5: RECORD

Record the scope, the pattern applied, and anything left undone in `refactor-plan.md`.
