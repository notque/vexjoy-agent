# Plan files

The `pretool-plan-gate` hook advises on Write and Edit under the project root's `agents/` and `skills/` unless `task_plan.md` exists in
the project root and was modified in the last 24 hours. The gate never edits or deletes the file. Create it for Simple+ work;
skip it for Trivial.

```markdown
# Task Plan: [Brief Description]

## Goal
[One sentence describing the end state]

## Phases
- [ ] Phase 1: ...

## Key Questions
## Decisions Made
## Errors Encountered

## Status
**Currently in Phase X** - [What I'm doing now]
```

Mark phases done and update Status as you go; hooks re-inject the plan after context compaction.
