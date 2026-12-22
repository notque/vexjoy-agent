---
name: toolkit
description: "Toolkit management: create and evaluate skills, agents, and hooks, manage routing tables, audit toolkit drift, apply Claude updates and retros, and generate AGENTS.md."
user-invocable: true
allowed-tools:
  - Read
  - Write
  - Edit
  - Bash
  - Glob
  - Grep
  - Agent
  - Task
  - Skill
routing:
  not_for: "application code (use workflow), code review (use review), running a retro or session handoff (use process)"
  triggers:
    - "create skill"
    - "create agent"
    - "scaffold skill"
    - "scaffold agent"
    - "new skill"
    - "new agent"
    - "skill template"
    - "agent template"
    - "eval skill"
    - "evaluate agent"
    - "benchmark skill"
    - "benchmark agents"
    - "compare agents"
    - "A/B test agents"
    - "optimize description"
    - "evolve toolkit"
    - "toolkit evolution"
    - "self-improve"
    - "update routing tables"
    - "routing maintenance"
    - "generate claude.md"
    - "create claude.md"
    - "generate agents.md"
    - "create agents.md"
    - "bake-off"
    - "skill quality"
    - "weaker model"
    - "weak model uplift"
    - "improve skill for weaker models"
    - "edit skill"
    - "routing table governance"
    - "ADR management"
    - "toolkit maintenance"
    - "check coverage"
    - "skill compliance"
    - "hook standardization"
    - "cross-component consistency"
    - "upgrade agents"
    - "system upgrade"
    - "claude update"
    - "upgrade skills"
    - "adapt workflow"
    - "apply claude update"
    - "apply update"
    - "system health"
    - "update system"
    - "new claude version"
    - "apply retro"
    - "create hook"
    - "hook development"
    - "event handler"
    - "PostToolUse"
    - "PreToolUse"
    - "SessionStart"
    - "routing telemetry hook"
    - "hook registration"
    - "github rules"
    - "profile analysis"
    - "coding style extraction"
    - "github conventions"
    - "programming rules"
    - "enrich references"
    - "add reference files"
    - "prompt engineering"
    - "prompt skeletons"
    - "audit toolkit drift"
    - "factory drift audit"
    - "stale cli flags"
    - "broken skill references"
    - "token cost of a skill change"
    - "efficiency telemetry"
  category: meta-tooling
  pairs_with:
    - review
    - workflow
    - assessment
    - docs-sync-checker
    - testing
    - pr-workflow
---

# Toolkit

Pick the mode, load its file, and follow it. Use the repo scripts instead of doing a check by eye.

| Mode | Signals | Load |
|---|---|---|
| Create Skill | create, scaffold, or edit a skill; add reference files; optimize a description | `references/skill-creator.md` |
| Create Agent | create or scaffold an agent | `references/agent-creator.md` |
| Uplift for Weaker Models | make a skill work for a weaker model | `references/weak-model-uplift.md` |
| Compare Agents | A/B test, benchmark, bake-off | `references/blind-ab-tests.md`, and the section below |
| Evaluate Agent | grade or audit a skill or agent | `references/agent-evaluation.md` |
| Update Routing | routing tables, triggers, `INDEX.json` | `references/routing-table-updater.md` |
| Evolve Toolkit | find gaps, self-improve | `references/toolkit-evolution.md` |
| Audit Toolkit Drift | broken references, stale CLI flags, wrong counts | `references/drift-audit.md` |
| Generate AGENTS.md | create `AGENTS.md`, merge a `CLAUDE.md` | `references/generate-claudemd.md` |
| Governance | skill compliance, ADR status, consistency | `references/toolkit-governance.md` |
| System Upgrade | a Claude Code release, a goal change, apply a retro | `references/system-upgrade.md` |
| Hook Development | write, debug, or register a hook | `references/hook-development.md` |
| GitHub Profile Rules | extract a developer's conventions | `references/github-profile-rules.md` |
| Prompt Engineering | prompt contracts, model-specific counters, framing | `references/prompt-engineering.md` |
| Token cost | cost of a skill change, efficiency telemetry | `references/efficiency-telemetry.md` |

## Create Skill

1. **Choose public or private before you write.** A general skill with nothing personal, project-private, or account-specific goes in this repo. A skill tied to one private project, a person's voice, internal systems, or private data goes in a private overlay repo listed in `~/.claude/vexjoy/overlays.json`. When unsure, choose private. The repo's leak checks block private content in public files.
2. **Extend before you add.** Grep `skills/*/*/SKILL.md` for the domain. If a skill covers it, add a reference file there.
3. Say how a practitioner can judge the result in use. Use the shared method in `skills/process/craft/SKILL.md` and add only evidence that is specific to the domain.
4. Write, validate, test, and register as `references/skill-creator.md` says.

## Create Agent

The repo ships no agents. A request for one produces a skill reference that a `general-purpose` worker loads. Write an agent file only when the user asks for a private overlay agent.

## Compare Agents

1. Define tasks and grading before any run. When the result decides a ship, pass the difficulty pilot in `references/blind-ab-tests.md` first.
2. Run every variant on the same tasks. Collect cost with `python3 scripts/efficiency-report.py extract <transcript>`.
3. Grade blind with `agents/skill-creator/comparator.md`, and assertions with `agents/skill-creator/grader.md`.
4. Judge cost with `python3 scripts/efficiency-report.py compare`. A variant that leaves the pass rate flat and raises tokens or turns by more than 10% is flagged `cost_up_no_gain`.
5. To improve a description or a skill body automatically, load `references/agent-comparison/optimize-phase.md`. Options and scoring: `references/agent-comparison/optimization-guide.md`.

## Audit Toolkit Drift

`python3 scripts/audit-factory-drift.py` runs every check and exits 0. Use `--json` for the full list, `--check <name>` for one check, and `--strict` to exit 1 on findings. Clear every finding that names a file you changed.

## Builder node escalation

`scripts/graph-loop.py` sends a capability gap (`--result gap`) to a `builder` node that loads this skill:

1. Check whether a skill or reference already covers the domain.
2. Build the smallest thing that closes the gap: a reference in an existing skill first, then a new skill, then a pipeline (`skills/process/workflow/references/pipeline-scaffolder.md`).
3. Clear every `audit-factory-drift.py` finding that names it, run the targeted tests, then run `graph-loop.py run-check --node builder`, which runs `validate-references.py`.
4. Return to the graph's `verify` node so the original task finishes with the new capability.

## Dispatch a worker

Start the prompt with: "Read ~/.claude/skills/toolkit/references/<file> and follow it; load every file its Reference Loading Table matches."
