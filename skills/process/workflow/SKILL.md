---
name: workflow
description: "Structured multi-phase work: feature design to ship, specs and plans, objective loops and hill climbing, performance tuning, refactors, and pipeline creation."
user-invocable: true
allowed-tools:
  - Read
  - Write
  - Edit
  - Bash
  - Glob
  - Grep
  - Skill
  - Agent
  - Task
routing:
  force_route: true
  not_for: "code review (use review), testing (use testing), security (use security), lint or dead-code cleanup (use code-quality), branch cleanup (use pr-workflow), small one-off fixes (use quick)"
  triggers:
    - "multi-phase task"
    - "feature design"
    - "feature plan"
    - "feature implement"
    - "build feature end to end"
    - "full feature lifecycle"
    - "write spec"
    - "define requirements"
    - "create plan"
    - "create tasks"
    - "keep working until"
    - "iterate until done"
    - "drive this to done"
    - "make this faster"
    - "speed this up"
    - "reduce latency"
    - "profile and optimize"
    - "hill climb on this metric"
    - "tidy up"
    - "untangle"
    - "reorganize"
    - "structured pipeline"
    - "phased execution"
    - "multi-agent"
    - "task management"
    - "agent coordination"
    - "create pipeline"
    - "new pipeline"
    - "scaffold pipeline"
    - "build pipeline"
    - "pipeline creator"
  category: process
  pairs_with:
    - review
    - testing
    - security
    - pr-workflow
---

# Workflow

Plan around what the recipient will observe. First prove the simplest direct baseline, or state why a trial is unavailable. Compare each additional layer with that result, and retain it only for demonstrated outcome improvement or risk. After two failed attempts, pause to reassess the premise and choose a materially different approach; do not add a new loop, gate, or builder just to keep the old approach alive. Keep a final integrated comparison across work packages.

A verification phase counts what it checked: a pass over zero tests, cases, or samples is vacuous.

## Default Execution Model

All Simple and larger work runs on the loop-and-graph model (`skills/meta/do/references/graph-loop-default.md`, `scripts/graph-loop.py`):

- **Loop:** each node is a bounded `execute -> verify -> fix` cycle with `max_iterations` and exit-code checks.
- **Graph:** nodes connect by `pass`, `fail` (loop back), `gap` (builder escalation), and `always` edges, with parallel barriers.
- **Builder node:** a `gap` escalates once per source node to a gated `toolkit` node, which must verify before it returns control.

The modes below are specializations of this model.

## Mode Selection

| Request | Mode |
|---|---|
| Feature design, plan, implement, validate, release, end to end | [Feature Lifecycle](#feature-lifecycle) |
| Write a spec, create a plan, interview, pause, resume | [Planning](#planning) |
| Keep working until, drive to done | [Objective Loop](#objective-loop) |
| Make faster, reduce latency, hill climb | [Hill Climb](#hill-climb) |
| Refactor, create a component, upgrade, other structured work | [Ad-Hoc Workflow](#ad-hoc-workflow) |

Paths under `references/` resolve from `${CLAUDE_SKILL_DIR}`.

## Feature Lifecycle

DESIGN > PLAN > IMPLEMENT > VALIDATE > RELEASE. Each phase passes its gate before the next begins. If `.feature/` exists, run `python3 ~/.claude/scripts/feature-state.py status` and go to the phase it names. Otherwise enter by intent; "end to end" starts at DESIGN and runs every phase in order. Change state only with `feature-state.py`, never by editing state files. If an artifact is missing, go back to the phase that produces it.

| Phase | Reference | Needs | Produces |
|---|---|---|---|
| DESIGN | `references/fl-design.md` | -- | design.md |
| PLAN | `references/fl-plan.md` | design | Wave-ordered task list |
| IMPLEMENT | `references/fl-implement.md` | plan | Code changes |
| VALIDATE | `references/fl-validate.md` | implementation | Quality gate report |
| RELEASE | `references/fl-release.md` | passed validation | Merged PR |
| All: state conventions | `references/fl-shared.md` | -- | -- |

## Planning

Planning covers specs and saved plans. Execution goes through the `process` skill's Subagent mode or a workflow dispatch.

| Signal | Reference |
|---|---|
| Spec, user stories, requirements, acceptance criteria | `references/pl-spec.md` |
| Gray areas before planning | `references/pl-pre-plan.md` |
| "Interview me", "not sure", "poke holes" | `references/pl-depth-first-interview.md` |
| Implicit ambiguity in an implementation choice | `references/pl-ambiguity-triage.md` |
| Phase or session transition near | `references/pl-context-boundary.md` |
| Create a file-backed plan | `references/pl-plan-files.md` |
| Plan another executor will run | `references/pl-executor-ready-plan-template.md` |
| Check a plan before execution | `references/pl-check.md` |
| List, show, complete plans | `references/pl-manage.md` |
| Pause, hand off | `references/pl-pause.md` |
| Resume | `references/pl-resume.md` |

In interviews, ask independent questions together and dependent questions in sequence. Give a recommendation with each question.

## Objective Loop

1. **SPEC:** record the objective, DONE-CRITERIA, iteration budget (default 5), and what may never be done to satisfy a criterion. A criterion is a `command` (preferred: expected exit code or output) or, when no mechanical check exists, a `rubric` frozen now.
2. **STATE:** write `.objective/<slug>/state.md` from `references/ol-state-file.md`. A wakeup resumes from this file, never from conversation memory. If the file is missing, stop and ask for the objective again.
3. **ITERATE:** plan the smallest next step and route it through /do. The loop never edits inline.
4. **VERIFY:** re-run every check; a worker's "passes" claim does not count. Paste the exit code and output into the iteration log. A `rubric` goes to a fresh agent that did not produce the work and sees only the artifact and the rubric.
5. **RESCHEDULE or STOP:** all pass: report and stop. Unmet with budget left: update the state file and call `ScheduleWakeup` (270 s for active polling, 1200 s or more when idle). Budget spent: give an honest NOT-DONE report with the status of each criterion.

Never satisfy a criterion by weakening a hook, gate, test, or safety control. If that is the only visible path, stop and report the conflict.

## Hill Climb

One number moves and everything else stays fixed. Load `references/hill-climb.md` for the phases, `references/hc-domain-playbooks.md` for a pre-filled SPEC per domain, and `references/hc-ledger.md` for the ledger.

- One METRIC per loop. Promote a competing number to the FLOOR.
- Baseline N >= 5 runs, or N >= 10 for wall-clock. If the spread is at least the target improvement, stop: the harness is too noisy.
- Profile before the first change. Make one change per iteration and revert it if the FLOOR fails.
- Accept only a median delta above the variance tolerance (default: twice the baseline spread).
- Stop at the target, after K=3 iterations without improvement, or at the budget (default 8).

## Ad-Hoc Workflow

Match the workflow, load its reference, and follow its phases.

### Cost Gate

Skip the workflow for a single-file mechanical edit (use `quick`), a lookup, or a task one agent can finish. Escalate only for independent subtasks, a need for orthogonal verification, or a request for "comprehensive", "thorough", "adversarial", or "tournament".

### Worker Dispatch

A phase that dispatches a worker uses a fresh `general-purpose` agent. Its prompt names the domain skill to call and tells it to load every file that skill's Reference Loading Table matches. Each review or verification pass is a new worker. `references/project-coordinator/agent-capability-map.md` maps task types to skills.

### Workflow Catalog

| Category | Workflow | Reference |
|----------|----------|-----------|
| Code review | Comprehensive multi-wave review | `references/comprehensive-review.md` |
| Refactoring | Refactoring with test gates | `references/systematic-refactoring.md` |
| Content | Remove AI writing patterns | `references/de-ai-pipeline.md` |
| Creation | Skill | `references/skill-creation-pipeline.md` |
| Creation | Hook | `references/hook-development-pipeline.md` |
| Creation | ADR for a new component | `references/adr-template.md` |
| Creation | MCP server | `references/mcp-pipeline-builder.md` |
| Creation | Fallback when no route matches | `references/auto-pipeline.md` |
| Pipeline generator | Create a multi-component pipeline (runs the rows below) | `references/pipeline-orchestrator.md` |
| Pipeline generator | Domain research | `references/domain-research.md` |
| Pipeline generator | Chain composition | `references/chain-composer.md` |
| Pipeline generator | Scaffolding | `references/pipeline-scaffolder.md` |
| Pipeline generator | Test runner | `references/pipeline-test-runner.md` |
| Pipeline generator | Retro | `references/pipeline-retro.md` |
| Upgrade | System upgrade | `references/system-upgrade.md` |
| Upgrade | Toolkit improvement | `references/toolkit-improvement.md` |
| GitHub | Extract rules from a profile | `references/github-profile-rules.md` |
| GitHub | Fix PRs in other people's repos | `references/pr-fix-loop.md` |

Diagnosis goes to the `debugging` skill and formal research to the `research` skill.

### Terminology

"Workflow" is the canonical term. "Pipeline" is a legacy alias kept in routing keys, `meta.name` exports, and `pipeline-index.json`. Do not rename those identifiers.
