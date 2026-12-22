# Plan check

Check a plan before execution by working backward from its goal. A plan can
have every task filled in and still miss the goal.

## Phase 1: LOAD

Find the plan, in this order: an explicit path, `.feature/state/plan/`,
`plan/active/`, then plan text pasted by the user. No plan: BLOCK.

Take the goal from the plan's `## Goal` or `## Success Criteria`, then from
`.feature/state/design/`, then from the user's request. No goal: BLOCK.

Read the target repo's AGENTS.md. Number the requirements from the goal, the
design, and the success criteria.

## Phase 2: CHECK

| # | Dimension | Severity | Fails when |
|---|-----------|----------|---|
| 1 | Requirement coverage | Blocker | A requirement has no task |
| 2 | Task completeness | Warning | A task lacks files, action, or a verify step |
| 3 | Dependency correctness | Blocker | A task uses something a later or parallel task makes |
| 4 | Key links planned | Blocker | Parts get built and nothing connects them |
| 5 | Scope | Warning at 4 tasks, blocker at 5 or more | One plan holds too many tasks for one executor |
| 6 | Verification derivation | Warning | The checks prove tasks ran, not that the goal holds |
| 7 | Context compliance | Blocker | The plan contradicts a settled decision |
| 8 | Cross-plan data contracts | Blocker | Two plans disagree on a shared shape |
| 9 | AGENTS.md compliance | Blocker | A step breaks a repo rule |
| 10 | Achievability | Warning | A step depends on access or facts nobody has |

Each finding names the plan, dimension, severity, problem, and a fix hint.

## Phase 3: VERDICT

| Condition | Verdict |
|-----------|---------|
| No findings | **PASS** |
| Warnings only | **PASS with warnings** |
| Any blocker | **BLOCK**: revise |

Show the findings, blockers first, and the requirement-to-task table.

## Phase 4: REVISE (only on BLOCK)

Apply each fix hint, with the user's approval unless they asked for automatic
revision. Check again only the dimensions that had findings. Stop after three
rounds: list what remains as known risks and return
**PASS (with known risks)**.
