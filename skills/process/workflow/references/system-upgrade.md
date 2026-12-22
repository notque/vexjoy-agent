---
description: "6-phase pipeline for adapting agents, skills, and hooks to changes."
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
    - system upgrade
    - upgrade agents
    - claude update
    - upgrade skills
    - adapt workflow
    - system health
  pairs_with:
    - toolkit
  complexity: Complex
  category: meta
---

# System Upgrade Pipeline

Adapt skills, hooks, and scripts to an outside change. Load `~/.claude/skills/toolkit/references/system-upgrade.md` first: it holds the signal parsing and audit checklists.

### Phase 1: CHANGELOG

| Trigger | Signals | Input |
|---|---|---|
| `claude-release` | "claude update", "release notes" | Release notes: new hook events, tools, frontmatter fields, deprecations |
| `goal-change` | "we're moving to", "deprecate X" | What is now in scope, out of scope, and enforced everywhere |
| `telemetry-driven` | "routes are failing" | The commands below |

```bash
python3 ~/.claude/scripts/learning-db.py route-health
python3 ~/.claude/scripts/learning-db.py route-stats --by errors
```

Read the outcome basis before the rate: a rate built mostly on neutral outcomes describes the scorer, not the component. High traffic with many errors is an upgrade signal. No traffic is a retirement candidate.

**Gate:** at least 1 actionable signal, or stop.

### Phase 2: AUDIT

```bash
python3 ~/.claude/scripts/upgrade-diff.py
```

- `mode: "incremental"` with changes: audit only the files in `changed`.
- `mode: "incremental"` with `total_changed: 0`: report that nothing changed since the last upgrade, and stop. For a new outside change, run with `--full`.
- `mode: "full"`: audit all hooks and the skills the signals touch. Audit everything only when the user says "comprehensive" or "all".

Mark each affected component `deprecate`, `upgrade`, `create-new`, or `inject-pattern`.

### Phase 3: PLAN

Rank the changes: Critical (broken or insecure), Important (a missing capability that changes quality), Minor (alignment). Show the ranked plan with file paths. Continue if the user already authorized that scope; ask only about changes outside it. A plan-only request stops here.

### Phase 4: IMPLEMENT

Work on a branch. Dispatch one `general-purpose` worker per independent group with the file, the exact change, and the reason. Hook workers load toolkit's `hook-development.md`; skill and routing workers call `toolkit`. Make Minor edits directly.

### Phase 5: VALIDATE

Review the diff for lost rules, broken references, and changed contracts. Run the `testing` skill's Verification mode and the repo checks. Use Agent Evaluation scoring only on request.

### Phase 6: DEPLOY

Use `pr-workflow` to ship. The coordinator syncs the installed copy after the merge. Then record the baseline for the next incremental run:

```bash
python3 scripts/upgrade-diff.py --record
```
