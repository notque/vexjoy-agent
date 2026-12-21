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
    - "compose skills"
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
    - "improve reference depth"
    - "generate references"
    - "add reference files"
    - "reference enrichment"
    - "decompose skill"
    - "extract references"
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

When creating skills, specify how a practitioner can judge the result in context. Reuse the shared craft method and add only domain-specific evidence.

Fifteen modes covering the full toolkit lifecycle: creating and improving skills
and agents; evaluating agents; maintaining routing tables; generating AGENTS.md;
composing multi-skill DAGs; running the evolution loop; governance; drift audits; system upgrades; hook development; GitHub profile rule extraction; and model-aware prompt engineering. Classify the request
and follow the matching section.

## Builder Node Escalation

By default, graph runs (`scripts/graph-loop.py`, `skills/meta/do/references/graph-loop-default.md`) escalate capability gaps (`--result gap`) to a bounded `builder` node that invokes this skill:

1. Check whether an existing skill or reference owns the domain before adding a new one.
2. Scaffold the smallest candidate artifact: a reference in an existing skill first, a new skill only when no skill fits (`Create Skill`), or a workflow scaffold (`skills/process/workflow/references/pipeline-scaffolder.md`).
3. Clear every `audit-factory-drift.py` finding that names the candidate (it exits 0 either way), run targeted tests, then pass the builder node with `graph-loop.py run-check --node builder`, which runs `validate-references.py`.
4. Return control to the graph's `verify` node so the original task completes using the new capability.

---

## Mode Selection

| Mode | Signals | Section |
|------|---------|---------|
| **Skill Creator** | create skill, scaffold skill, new skill, build a skill | Create Skill |
| **Agent Creator** | create agent, scaffold agent, new agent | Create Agent |
| **Weak-Model Uplift** | weaker model, uplift skill, make a skill work for Opus 4.6, improve guidance from generated output | Uplift for Weaker Models |
| **Agent Comparison** | compare agents, A/B test agents, benchmark agents, benchmark skill, bake-off | Compare Agents |
| **Agent Evaluation** | evaluate agent quality, audit agent, grade agent, eval skill | Evaluate Agent |
| **Skill Composer** | compose skills, DAG orchestration, skill pipeline | Compose Skills |
| **Routing Tables** | update routing tables, sync routing, routing drift | Update Routing |
| **Toolkit Evolution** | evolve toolkit, self-improve, discover gaps | Evolve Toolkit |
| **Generate AGENTS.md** | generate agents.md, create agents.md, generate claude.md, create claude.md, init | Generate AGENTS.md |
| **Governance** | edit skill, routing governance, ADR lifecycle, hook standardization, consistency check | Load `references/toolkit-governance.md` |
| **Drift Audit** | audit toolkit drift, broken skill references, stale CLI flags, doc count drift | Audit Toolkit Drift |
| **System Upgrade** | claude update, upgrade skills, apply update, apply retro | Load `references/system-upgrade.md` |
| **Hook Development** | create hook, PreToolUse, PostToolUse, SessionStart, hook registration | Load `references/hook-development.md` |
| **GitHub Profile Rules** | github rules, profile analysis, coding style extraction | Load `references/github-profile-rules.md` |
| **Prompt Engineering** | prompt engineering, prompt skeletons, model-aware prompting, framing rules | Load `references/prompt-engineering.md` |

---

## Create Skill

Phases: **INTENT -> DRAFT -> TEST -> REGISTER**

1. **Capture intent.** What should the skill do? When should it trigger? What output? Are outputs objectively verifiable (code, data) or subjective (writing, design)?
2. **Choose public or private.** Decide before you write anything. A skill that is general and holds nothing personal, project-private, or account-specific goes in this repo. A skill tied to one private project, a person's voice, internal systems, or private data goes in a private overlay repo listed in `~/.claude/vexjoy/overlays.json`. When unsure, choose private. The repo's prompt-leak and private-leak checks block private content in public files.
3. **Duplicate check.** Run `grep -i "<domain>" skills/*/*/SKILL.md` to check existing coverage. If an umbrella skill covers the domain, add a reference file instead.
4. **Write SKILL.md.** Follow `references/skill-creator/skill-template.md` for frontmatter structure. Apply Dense-Complete Writing standard. Frontmatter must include: name, description, routing (triggers, not_for, category, pairs_with), allowed-tools.
5. **Test.** Try 3 should-trigger, 2 should-not-trigger, and 2 near-miss prompts with the skill loaded. Revise the SKILL.md until routing and output are right.
6. **Register.** Run `python3 scripts/generate-skill-index.py` to update routing.

Load `references/skill-creator.md` for the full workflow. Deep references in `references/skill-creator/` cover progressive disclosure, artifact schemas, complexity tiers, error catalog, enrichment workflow, and more.

Scripts: `skills/meta/toolkit/scripts/skill-creator/`

---

## Create Agent

Repo agents are retired (plan 009). A request for a new agent in this repo produces a skill reference, or a new skill when no skill fits. Work runs in the main thread; when dispatch pays, a fresh `general-purpose` worker loads the skill and the reference.

Phases: **DISCOVER -> DESIGN -> SCAFFOLD -> REGISTER -> VALIDATE**

1. **Discover.** Find the owning skill: `grep -ril "<domain>" skills/*/*/SKILL.md skills/*/*/references/`. If a skill reference already covers the domain, extend it instead of adding a new one.
2. **Design.** Decide the owning skill (or a new skill), reference slug, the Reference Loading Table signals that load it (3-6 specific phrases), allowed tools for a worker that loads it, depth files under `references/<slug>/`, and activation cases.
3. **Scaffold.** Write `skills/<category>/<skill>/references/<slug>.md` (depth in `references/<slug>/`) and add its row to the skill's Reference Loading Table. For a new skill, use Create Skill. Follow `docs/PHILOSOPHY.md` for structure.
4. **Register.** Run `python3 scripts/generate-skill-index.py` when skill frontmatter changed.
5. **Validate.** Run `python3 scripts/validate-references.py --check-placeholders`, `--check-size`, and `--check-skill-calls`. Test activation with the 3+2+2 prompt set against the loading-table signals.

**Private overlay agent (user request only).** When the user asks for an agent file, write it in `private-agents/`, use `references/agent-creator/agent-frontmatter-template.md`, index it into `agents/INDEX.local.json` with `python3 scripts/generate-agent-index.py --include-private`, and validate it with `python3 scripts/validate-references.py --agent <name> --agents-dir private-agents`.

Load `references/agent-creator.md` for full phases. Deep references in `references/agent-creator/` cover design patterns, frontmatter template (overlay agents), eval design.

---

## Uplift for Weaker Models

Improve a skill, agent, or shared guide until a weaker model produces strong output with it. Load `references/weak-model-uplift.md` and follow its steps:

1. **Pick the target from data.** Query `~/.claude/learning/usage.db` and `learning.db` for heavily used or failing skills.
2. **Build tasks and checks first.** 4–8 tasks plus 1–2 held-out tasks; deterministic checks and a yes/no rubric written before any run.
3. **Run the arms.** No guidance and current guidance, two samples per task minimum, with `python3 scripts/weak_model_run.py`.
4. **Score and look.** Checks, rubric, your own review of every artifact, optional Jev questions on extracted facts. Compare token and turn cost per arm with `python3 scripts/efficiency-report.py compare`.
5. **Turn failures into rules.** Concrete values, before/after examples, runnable checks; delete stale instructions; examples from unrelated products.
6. **Rerun** the guided arm and held-out tasks; stop when gains flatten or after three rounds.
7. **Report and ship** a per-round table with held-out results, cost, and caveats in the PR body.

---

## Compare Agents

Controlled benchmarks comparing agent variants on identical tasks.

1. **Select variants.** Identify the agents to compare (2-4 variants).
2. **Design benchmark.** Load `references/agent-comparison/benchmark-tasks.md`. Select 5-10 representative tasks covering the agent's domain. When the result decides a ship, also load `references/blind-ab-tests.md` and pass its difficulty pilot before the main run.
3. **Execute.** Run each task with each variant. Collect: output quality, time, and efficiency (turns, tool calls, tokens, cache-read ratio) with `python3 scripts/efficiency-report.py extract <transcript>`.
4. **Grade.** Apply rubric from `references/agent-comparison/grading-rubric.md`. Score each dimension. Judge cost with `python3 scripts/efficiency-report.py compare`: a variant that leaves pass rate flat and raises tokens or turns past 10% is flagged `cost_up_no_gain`. Load `references/efficiency-telemetry.md`.
5. **Report.** Use `references/agent-comparison/report-template.md`. Include: methodology, per-task scores, aggregate rankings, cost analysis, recommendation.
6. **Optimize.** Load `references/agent-comparison/optimize-phase.md` to improve the winning variant further.

Load `references/agent-comparison.md` for the full methodology.

---

## Evaluate Agent

Static structural and standards-compliance grading with a 90-point deterministic scorer.

1. **Read the agent file.** Extract frontmatter, body sections, reference files.
2. **Score.** Apply rubric from `references/agent-evaluation/scoring-rubric.md`. Categories: identity (15 pts), expertise (20 pts), routing (15 pts), references (15 pts), workflow (15 pts), standards (10 pts).
3. **Report.** Use `references/agent-evaluation/report-templates.md`. Include: per-category scores, specific findings, improvement recommendations.
4. **Batch mode.** For multiple agents: `references/agent-evaluation/batch-evaluation.md`.

Load `references/agent-evaluation.md` for the full methodology.

---

## Compose Skills

DAG-based multi-skill orchestration with dependency resolution.

1. **Define the DAG.** List skills in execution order. Identify dependencies (skill B needs output from skill A).
2. **Check compatibility.** Load `references/skill-composer/compatibility-matrix.md`. Verify input/output contracts between skills.
3. **Build the pipeline.** Load `references/skill-composer/composition-patterns.md` for orchestration patterns (serial, parallel, fan-out, conditional).
4. **Execute.** Run skills in DAG order. Pass outputs between skills via the defined contracts.
5. **Validate.** Check all skills completed. Verify final output meets the composite goal.

Load `references/skill-composer.md` for the full methodology. See `references/skill-composer/examples.md` for worked examples.

Scripts: `skills/meta/toolkit/scripts/skill-composer/`

---

## Update Routing

5-phase pipeline: SCAN -> EXTRACT -> GENERATE -> UPDATE -> VERIFY.

1. **SCAN.** Run `python3 scripts/generate-skill-index.py` to discover all skills and agents.
2. **EXTRACT.** Parse frontmatter from each SKILL.md and agent file. Extract triggers, description, category, complexity.
3. **GENERATE.** Build `skills/INDEX.json` and `agents/INDEX.json`.
4. **UPDATE.** Write index files. PostToolUse hooks auto-regenerate on individual edits; this covers bulk changes and drift.
5. **VERIFY.** Compare generated index against discovered files. Report missing entries, conflicts, or stale entries.

Load `references/routing-table-updater.md` for full phases. Deep references in `references/routing-table-updater/` cover routing format, extraction patterns, conflict resolution, batch mode.

---

## Evolve Toolkit

7-phase pipeline: DISCOVER -> DIAGNOSE -> PROPOSE -> CRITIQUE -> BUILD -> VALIDATE -> EVOLVE.

1. **DISCOVER.** Audit recent sessions for routing failures, skill gaps, agent weaknesses, user friction.
2. **DIAGNOSE.** Load `references/toolkit-evolution/diagnose-scripts.md`. Run gap analysis scripts. Identify patterns.
3. **PROPOSE.** Generate 3-5 improvement proposals with expected impact, effort, risk.
4. **CRITIQUE.** Apply multi-perspective review to proposals.
5. **BUILD.** Implement the approved proposals using the appropriate mode above (create skill, create agent, etc.).
6. **VALIDATE.** Run tests and validators on new/changed components.
7. **EVOLVE.** Update evolution history at `references/toolkit-evolution/evolution-history.md`.

Load `references/toolkit-evolution.md` for the full pipeline.

---

## Audit Toolkit Drift

One command runs every drift check: broken repo paths in skills/ code spans, broken markdown links, script flags that argparse rejects, wrong "N skills" counts, and skills missing from the index or routing manifest.

1. **Run.** `python3 scripts/audit-factory-drift.py` (advisory, exit 0). Add `--json` for the full list, `--check <name>` for one check, `--strict` to exit 1 on findings.
2. **Fix by reason.** `folded`: rewrite the path to the suggestion. `same-name`: confirm the candidate before rewriting. `missing`: delete or repair the sentence. Count drift on files you add: report the expected change and let the coordinator update the counts.
3. **Allowlist only by design.** A path that lives outside this repo (a user's project, a template example) goes in `scripts/factory-drift-allowlist.txt` with a reason.
4. **Rerun** until the checks you touched report zero.

Load `references/drift-audit.md` for checks, reason codes, and allowlist rules.

---

## Generate AGENTS.md

4-phase pipeline: SCAN -> DETECT -> GENERATE -> VALIDATE.

1. **SCAN.** Check for existing AGENTS.md. If present, write to `AGENTS.md.generated` for comparison. If a `CLAUDE.md` or `.claude/CLAUDE.md` exists, merge its content into AGENTS.md and delete the CLAUDE.md after user confirmation, because a CLAUDE.md makes Claude Code skip AGENTS.md. Detect language, framework, build system from repo files.
2. **DETECT.** Identify domain enrichment opportunities. Load `references/generate-claudemd/examples-and-errors.md` for language-specific patterns.
3. **GENERATE.** Load template from `references/generate-claudemd/CLAUDEMD_TEMPLATE.md`. Fill sections: one-line overview, commands, conventions the code does not show, testing, and pitfalls. Leave out directory maps and architecture tours: an agent reads those from the code, and they go stale.
4. **VALIDATE.** Run all documented commands. Verify paths exist. Check for secrets in output.

Optional modes: subdirectory AGENTS.md for monorepos; minimal mode (overview + commands + pitfalls only).

---

## Dispatching a Toolkit Worker

Repo agents are retired. When a toolkit task goes to a worker (a hook change in an upgrade, a parallel governance sweep), dispatch a fresh `general-purpose` agent whose prompt starts: "Read ~/.claude/skills/toolkit/references/<file> and follow it; load every file its Reference Loading Table matches."

## Deep References

Load when the task needs detailed schemas, templates, or methodology.

| Mode | Key References |
|------|---------------|
| Skill Creator | `references/skill-creator.md`, `references/skill-creator/{skill-template,progressive-disclosure,complexity-tiers,error-catalog,enrichment-workflow}.md` |
| Agent Creator | `references/agent-creator.md`, `references/agent-creator/{agent-design-patterns,agent-frontmatter-template,agent-eval-design}.md` |
| Weak-Model Uplift | `references/weak-model-uplift.md` |
| Agent Comparison | `references/agent-comparison.md`, `references/agent-comparison/{methodology,grading-rubric,benchmark-tasks,report-template,optimize-phase}.md` |
| Efficiency Telemetry | `references/efficiency-telemetry.md`: metric definitions, runtime coverage, where A/B rows carry them, the token/turn judging rule |
| Drift Audit | `references/drift-audit.md`: checks, reason codes, allowlist, fix order |
| Blind A/B Tests | `references/blind-ab-tests.md`: difficulty pilot, real-bug corpus, arm parity, grader validation, position bias, power, pre-registration, recompute audit |
| Agent Evaluation | `references/agent-evaluation.md`, `references/agent-evaluation/{scoring-rubric,report-templates,batch-evaluation}.md` |
| Skill Composer | `references/skill-composer.md`, `references/skill-composer/{compatibility-matrix,composition-patterns,skill-patterns,examples}.md` |
| Routing Tables | `references/routing-table-updater.md`, `references/routing-table-updater/{routing-format,extraction-patterns,conflict-resolution,examples}.md` |
| Toolkit Evolution | `references/toolkit-evolution.md`, `references/toolkit-evolution/{diagnose-scripts,evolution-history,evolve-preferred-patterns}.md` |
| Generate AGENTS.md | `references/generate-claudemd.md`, `references/generate-claudemd/{CLAUDEMD_TEMPLATE,examples-and-errors}.md` |
| Governance | `references/toolkit-governance.md`, `references/toolkit-governance/{frontmatter-compliance,routing-table-patterns,adr-lifecycle,hook-standardization}.md` |
| System Upgrade | `references/system-upgrade.md`, `references/system-upgrade/{upgrade-signal-parsing,component-audit-checklists,upgrade-failure-modes}.md` |
| Hook Development | `references/hook-development.md`, `references/hook-development/{architecture,preferred-patterns,code-examples,telemetry-database}.md` |
| GitHub Profile Rules | `references/github-profile-rules.md`, `references/github-profile-rules/{rule-categories,github-api-patterns}.md` |
| Prompt Engineering | `references/prompt-engineering.md`: model-family counters, 5-line prompt skeletons, positive framing, context-packing order |

## Scripts and Agents

| Mode | Scripts | Agents |
|------|---------|--------|
| Skill Creator | `skills/meta/toolkit/scripts/skill-creator/` | `skills/meta/toolkit/agents/skill-creator/` |
| Skill Composer | `skills/meta/toolkit/scripts/skill-composer/` | -- |
| Weak-Model Uplift | `scripts/weak_model_run.py` (repo root) | -- |
| Agent Comparison, Skill Creator | `scripts/efficiency-report.py` (repo root) | -- |
| Drift Audit | `scripts/audit-factory-drift.py` (repo root) | -- |
| Routing Tables | `skills/meta/toolkit/scripts/routing-table-updater/` | -- |
| Agent Comparison | `skills/meta/toolkit/scripts/agent-comparison/` | -- |
| Prompt Engineering | `scripts/prompt_presets.py` (repo root) | -- |
