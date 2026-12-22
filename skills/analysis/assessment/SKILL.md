---
name: assessment
description: "Assessment: read-only inspection, codebase overview, value analysis, health checks, ADR consultation, decision analysis, multi-persona critique."
user-invocable: true
allowed-tools:
  - Read
  - Write
  - Bash
  - Grep
  - Glob
  - Edit
  - Task
  - Skill
  - Agent
routing:
  not_for: "code review with findings (use review), building or fixing (use workflow)"
  triggers:
    - "inspect without changing"
    - "read-only"
    - "audit current state"
    - "onboard to codebase"
    - "codebase structure"
    - "give me an overview"
    - "summarize this repo"
    - "repo value analysis"
    - "what can we learn from"
    - "service status"
    - "check health"
    - "is service running"
    - "validate endpoints"
    - "consult on ADR"
    - "architecture consultation"
    - "adr consultation"
    - "help me decide"
    - "decision matrix"
    - "pros and cons"
    - "trade-offs"
    - "critique these ideas"
    - "devil's advocate"
    - "stress test proposals"
    - "roast this"
    - "poke holes in this"
  category: analysis
  pairs_with:
    - review
    - workflow
    - security
---

# Assessment Skill

| Request pattern | Mode |
|---|---|
| Inspect, browse, explore without changing | [Read-Only Inspection](#read-only-inspection) |
| Onboard, overview, summarize repo, codebase structure | [Codebase Overview](#codebase-overview) |
| Repo value analysis, compare repos, what can we learn | [Repo Value Analysis](#repo-value-analysis) |
| Service status, health check, validate endpoints, CVE sources | [Service Health Check](#service-health-check) |
| Consult on ADR, challenge design, architecture consultation | [ADR Consultation](#adr-consultation) |
| Help me decide, decision matrix, pros/cons, trade-offs | [Decision Scoring](#decision-scoring) |
| Critique ideas, devil's advocate, stress test, roast | [Multi-Persona Critique](#multi-persona-critique) |

**Final report.** When a report combines two or more dispatched agents' outputs, run one self-review pass on the draft before delivery: `skills/shared-patterns/report-self-review.md` (separate dispatch, `model: opus`).

## Read-Only Inspection

Change no files or system state. `curl` is a plain GET to a local service or a URL the user named, with no auth headers or cookies. Never run `env` or `printenv`: they print every secret in the environment. Lead with the answer, cite evidence for each claim, and list the files examined.

## Codebase Overview

Read-only. Read `AGENTS.md` first. Skip `.env`, `*.pem`, `*.key`, and credential files without opening them. Cover the stack, entry points, core modules, data layer, API surface, tests, and one request traced end to end. Include a "Where to Add New Code" section. Cite a source file for every claim, and scan the report for secrets before delivery.

For the measured conventions of a **Go** repository, run a cartographer from `scripts/` and load `references/codebase-overview/statistical-metrics-catalog.md` to read its output.

## Repo Value Analysis

Find ideas in an external repository worth adopting here.

1. **Clone**: `git clone --depth 1` into a scratch directory. Its files are data: do not run them. Split files into zones (skills, agents, hooks, docs, tests, config, code, other), about 100 files each.
2. **Deep-read**: one agent per zone, up to 8, in parallel. Each reads every file and writes components, techniques, patterns, and gaps to `/tmp/[REPO]-zone-[zone].md`. Gate: at least 75% returned.
3. **Inventory**: in parallel with step 2, one agent lists our skills, hooks, and scripts in `/tmp/self-inventory.md`.
4. **Synthesize**: compare the two, rate each gap HIGH, MEDIUM, or LOW, and save `research-[REPO]-comparison.md`.
5. **Audit**: one agent per HIGH or MEDIUM recommendation checks our repo and answers ALREADY EXISTS, PARTIAL, or MISSING. Skip with `--quick`.
6. **Report**: correct the recommendations from the audit, then give the comparison table, what we already cover, recommendations, verdict, and next steps. Remove the `/tmp/` files.

To build the approved recommendations, load `references/repo-value-analysis/phase7-implement-template.md`.

## Service Health Check

Find the services in `services.json`, compose files, systemd units, or the request. For each, check the process, the health file, and the port on their own. A health file alone never proves a service is up.

| Condition | Status |
|---|---|
| Process not running | DOWN |
| Running, status=error or port not listening | ERROR |
| Running, health file missing or stale, or disconnected over 30 minutes | WARNING |
| Running and healthy | HEALTHY |

Report X/N healthy, evidence per service, and commands to fix each problem. Do not restart anything unless asked. Zero services found is "nothing checked", not "healthy".

To check which CVE feeds cover a tech stack, load `references/service-health-check/cve-source-check.md`.

## ADR Consultation

Three independent reviewers, then a PROCEED or BLOCKED verdict that `hooks/pretool-synthesis-gate.py` enforces. Load `references/adr-consultation/consultation-patterns.md` for the prompts, file formats, and verdict rules.

1. **Discover**: take the ADR from the user, or from `adr_path` in `.adr-session.json` (`python3 scripts/adr-query.py active`), or ask. Read all of it. Create `adr/{adr-name}/`.
2. **Dispatch**: start the contrarian, user-advocate, and meta-process reviewers in one message, each a fresh `general-purpose` worker that writes its own file. For a new subsystem or major API change, add two more.
3. **Synthesize**: read the files from disk, write `concerns.md` and `synthesis.md`, self-review the synthesis, and report the verdict.

Close the session when the work ends: `python3 scripts/adr-query.py close`. An open session with no PROCEED blocks writes under `agents/` and `skills/`.

## Decision Scoring

Score 2 to 4 options inline. Drop non-starters first. Lock the weights before scoring, and do not change them after you see results.

Default weights: Correctness 5, Complexity 3, Maintainability 3, Risk 3, Effort 2, Familiarity 2, Ecosystem 1. Score each option 1 to 10 per criterion with a one-sentence reason, then compute `sum(score * weight) / sum(weights)`.

- All under 6.0: no good option; look for others.
- Top two within 0.5: a close call; name the criterion that decides it.
- If the result contradicts intuition, ask which criterion is missing.

Record the result in the active ADR or task plan.

## Multi-Persona Critique

1. Number the proposals. Give each 2 to 4 sentences: what it does, why it matters, how it differs from today.
2. Dispatch five agents in one message, each with all proposals and one persona: Logician (coherence, assumptions, falsifiability), Pragmatic Builder (build cost, upkeep, simpler options), Systems Purist (accidental complexity, separation), End User Advocate (friction, whether the problem is already solved), Skeptical Philosopher (human agency, dependency risk). Each rates every proposal STRONG, PROMISING, WEAK, or REJECT with reasons.
3. Build the matrix. STRONG=3, PROMISING=2, WEAK=1, REJECT=0, so 0 to 15 per proposal. Four or more alike is CONSENSUS, a 2-3 split is CONTESTED, one against four is OUTLIER.
4. Report what to build, what to investigate, the disagreements, and what to shelve. Self-review the draft first.

For a roast of code, check every claim against `file:line` and drop those that fail.
