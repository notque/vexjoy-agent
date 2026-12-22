---
name: process
description: "Session process: retrospectives, handoff and pickup, and subagent-per-task plan execution."
user-invocable: true
argument-hint: "[retro|handoff|subagent]"
allowed-tools:
  - Read
  - Write
  - Edit
  - Bash
  - Grep
  - Glob
  - Task
  - Agent
routing:
  not_for: "multi-phase feature work (use workflow), code review (use review), running improve handoff plans (use improve), skill, hook, or routing maintenance (use toolkit)"
  triggers:
    - "route health"
    - "routing telemetry"
    - "review roi"
    - "hand off this session"
    - "package session state"
    - "session pickup"
    - "rehydrate session state"
    - "ran out of usage"
    - "hit the usage limit"
    - "continue from the other account"
    - "pick up where the last session left off"
    - "subagent per task"
    - "fresh context execution"
    - "plan execution"
    - "execute plan with agents"
    - "retro"
  category: process
  pairs_with:
    - workflow
    - testing
    - pr-workflow
---

# Process Skill

Three modes. Parse the request to pick one. Default to **retro** when ambiguous.

| Signal | Mode |
|--------|------|
| Routing stats, review ROI, retro | **Retro** |
| Hand off, package state, session pickup, rehydrate | **Handoff** |
| Subagent per task, execute plan, fresh context | **Subagent** |

---

## Mode: Retro

Read-only retrospective. Store: `learning.db` (routing/review telemetry via `scripts/learning-db.py`).

### Subcommands

| Argument | Action |
|----------|--------|
| routing, route health | Run `python3 ~/.claude/scripts/learning-db.py route-health`, then `route-stats --by agent` (or the user's dimension). Present outcome basis before rates. |
| reviews, review ROI | Run `learning-db.py review-roi` and `review-fps`. Present cost, findings, and false positives per agent in one table. |

For comparisons: `learning-db.py route-delta --from SHA_OR_DATE --to SHA_OR_DATE`.

### Recording a lesson

When a session turns up a lesson worth keeping, put it in the skill that owns
that kind of work: its `SKILL.md` or one of its references, stated as a plain
rule. Do not leave it as a loose note in an `AGENTS.md`, a memory file, or a
report. If no skill owns the work, propose one through the `toolkit` skill.

---

## Mode: Handoff

Two submodes sharing one state contract. HANDOFF packages work for the next
session. PICKUP rehydrates from that package.

### Handoff (ending/pausing work)

Produce a bullet package with these sections:

1. **Scope/status** -- task in one line, finished vs. remaining, blockers.
2. **Working tree** -- `git status -sb`; note unpushed commits and worktree path.
3. **Branch/PR** -- branch, PR URL, CI status (`gh pr checks`).
4. **Live processes** -- summarize relevant processes with attach/tail commands. Redact secrets.
5. **Tests/checks** -- commands, results, checked revision, log paths.
6. **Next steps** -- remaining actions in execution order.
7. **Risks/gotchas** -- flaky tests, feature flags, approvals needed.

Gate: every process has a copy-paste command; every pending step is ordered.

### Pickup (starting on existing work)

1. Read the handoff and repository instructions. Run `python3 ~/.claude/scripts/handoff-staleness.py <handoff.md>` to check branch, commit, file, and age drift before trusting saved state.
2. Confirm branch, local commits, worktree path (`git status -sb`).
3. Check CI/PR (`gh pr view --comments`).
4. Check live processes from the handoff. Attach or tail logs.
5. Rerun only invalidated or missing checks.
6. Write next 2-3 actions as bullets, then execute.

Gate: branch, PR state, and first action confirmed. Observed state wins over handoff.

### Pickup with no handoff file

When the last session stopped without a handoff (usage limit, crash, closed
terminal, a switch to another account), rebuild state from its transcript:

1. Find the transcript. Sessions are JSONL files under `<config-dir>/projects/<project-slug>/`.
   The default config dir is `~/.claude`; other accounts' dirs are listed in
   `~/.claude-accounts/accounts.json`. Take the newest file for the project.
2. Read the last user requests and the last assistant actions (tool calls and
   results) with a script, not by loading the whole file. Extract the task,
   what finished, what was in flight, and any pending question.
3. Verify against the live state (steps 2-5 of Pickup above). Observed state
   wins over the transcript.
4. State the recovered task and next action in one or two lines, then continue
   without waiting.

Constraints: separate observed from inherited results. Redact secrets. Scale detail
to the next action.

---

## Mode: Subagent

Execute a plan with fresh implementer subagents. Planning owns the plan format;
this mode owns dispatch and integration.

### Phase 1: SETUP

1. Read the plan once. Extract tasks with text, files, dependencies, and verify commands.
2. Track tasks as pending/in-progress/complete.
3. Capture `BASE_SHA` (`git rev-parse HEAD`), project conventions, and relevant context.
4. Check scope overlap: `python3 scripts/check-scope-overlap.py --tasks '<json>'`. Serialize overlapping writes; parallelize independent groups. Each writer claims its scope with `scripts/scope-claims.py claim` before editing (`skills/meta/do/references/scope-claims.md`).

Gate: tasks, BASE_SHA, context, and scope checks ready.

### Phase 2: EXECUTE (per task)

1. Dispatch one fresh implementer with the full task text, files, verify
   commands, and context. It has not seen the plan or this session. For an
   executor-ready plan, append the block in `implementer-prompt.md`.
2. Dispatch a fresh reviewer that did not write the code. It checks the diff
   against the task's requirements first, then code quality. Fix requirement
   failures before quality findings.
3. After three failed reviews of one task, stop and report.

Gate: requirements and code quality pass per task.

### Phase 3: FINALIZE

1. Review combined `BASE_SHA..HEAD` diff for cross-task conflicts and integration issues.
2. Follow the authorized completion path (`pr-workflow`).

Gate: combined changes work, required checks pass.

