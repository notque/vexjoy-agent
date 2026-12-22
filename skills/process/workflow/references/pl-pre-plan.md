# Pre-planning discussion

Settle how to build scoped work before a plan exists. This step never adds
scope and never asks whether the work should happen; an ambiguity that implies
new scope goes under OUT.

## Phase 0: PRIME

1. Read AGENTS.md, `.feature/state/design/`, relevant files in `adr/`, and
   `task_plan.md`. Decisions already there are carried forward and never asked
   again. When a design and an ADR disagree, tell the user.
2. Pick the mode: the one the user named; else **Assumptions** when the area has
   10 or more source files; else **Discussion**.
3. Ask once: "Is there existing code, ours or external, that behaves the way you
   want?" Add the answer to the canonical references.

## Phase 1: EXECUTE

**Discussion mode.** Present 3-6 decisions, all at once, each with 2-3 options,
one-line trade-offs, and a recommendation. Leave out questions with one sensible
answer. Add **Blindspots**: decisions the user did not raise but must make, such
as data retention, failure behavior, or migration. They count toward the 3-6.
When the user defers, take the recommendation and record "defaulted to
recommendation". More than 10 open decisions means the task should be split.

**Assumptions mode.** Read 5-15 files, then list what you believe, most certain
first. The user corrects only what is wrong; aim for 2-4 corrections.

```markdown
### Assumption: [name]
- **Claim**: [what you believe]
- **Evidence**: `path/to/file.ext:42`: [pattern seen]
- **Confidence**: Confident | Likely | Unclear
- **If wrong**: [consequence]
```

Confident needs several files or explicit configuration; Likely needs one file;
no evidence means Unclear. Accept Confident and Likely items unseen only when the
user turned on auto-approval.

## Phase 2: COMPILE OUTPUT

Both modes write the same document, because the plan phase and
`pl-depth-first-interview.md` depend on the shape:

```markdown
# Pre-Planning Context: [Task Name]

## Resolved Decisions

- **[ID]**: [Choice made]. [Rationale]

## Carried Forward

- **[ID]**: [Decision] (from [source]: design doc / ADR / prior resolution)

## Scope Boundary

- **IN**: [What this task covers]
- **OUT**: [What this task explicitly does not cover]

## Canonical References

- `path/to/file.ext`: [why it is authoritative for this work]

## Mode Used

[Discussion | Assumptions]: [why]
```

| Context | Save to |
|---|---|
| Feature lifecycle | `.feature/state/design/pre-planning-context-FEATURE.md` |
| Standalone | `task_plan_context.md`, beside `task_plan.md` |

Report the path and any assumption still Unclear, then go to planning.
