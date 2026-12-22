# File-backed plans

Use a plan file when work has three or more phases, needs research, or will
outlast one context. Skip it for a lookup or a small edit.

## `task_plan.md`

```markdown
# Task Plan: [Brief Description]

## Goal
[One sentence describing the end state]

## Phases
- [ ] Phase 1: [First phase]
- [ ] Phase 2: [Second phase]

## Key Questions
1. [Question to answer before proceeding]

## Decisions Made
- [Decision]: [Rationale]

## Errors Encountered
- [Error]: [Resolution]

## Deviations
- [What differed from plan]: [Conservative option chosen]

## Status
**Currently in Phase 1** - Creating plan
```

Goal, Phases, Key Questions, and Status are required. Research goes in
`notes.md`.

- **Deviations rule**: when reality differs from the plan, pick the conservative
  option, log it under Deviations, and keep going. Do not stall, and do not
  quietly rewrite the goal.
- **Order by what may change**: put data models, interfaces, and user-facing
  behavior first, and renames, wiring, and cleanup last. Early feedback then
  wastes the least work.
- Read the plan again at the start of each phase and before you report. Update
  the checkbox and Status when a phase ends.
- At the end, remove scratch files and keep `task_plan.md`.
