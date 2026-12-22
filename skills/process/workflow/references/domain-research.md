---
description: "Discover and classify subdomains for pipeline generation."
user-invocable: false
allowed-tools:
  - Read
  - Write
  - Bash
  - Grep
  - Glob
  - Edit
  - Agent
routing:
  triggers:
    - research domain
    - discover subdomains
    - domain decomposition
    - what pipelines
    - domain research
  pairs_with:
    - pipeline-scaffolder
    - assessment
  complexity: Medium
  category: meta
---

# Domain Research

Find the subdomains of a domain and the kind of pipeline each one needs. The output is a Component Manifest for `chain-composer.md`. Artifacts go in `/tmp/pipeline-{run-id}/`; each phase writes `content.md` and `manifest.json` (`python3 ~/.claude/scripts/artifact-utils.py create-manifest`).

Inputs: the domain name, a run ID, and the operator profile (`hooks/operator-context-detector.py` reports it; default personal).

### Phase 1: DISCOVER

Directory `phase-1-research/`, schema `research-artifact`. Dispatch 4 parallel workers (`--research-agents N`, 2-6), each with a 5-minute timeout, the shared context, and its own output file:

1. **Domain:** candidate subdomains, common tasks, workflow boundaries.
2. **Inventory:** what the toolkit already has. Search `skills/INDEX.json`, `skills/*/*/references/`, hooks, scripts, and `agents/INDEX.local.json` if present.
3. **Workflow patterns:** which step families in `pipeline-scaffolder/references/step-menu.md` fit.
4. **References:** external specs, and artifacts a script could validate.

**Gate:** 3 of 4 workers succeed; retry a failed one once. With fewer, mark the phase `partial` and continue only if at least 1 subdomain was found.

### Phase 2: CLASSIFY

Directory `phase-2-classify/`, schema `structured-corpus`. For each subdomain record:

- **Task type:** one of `generation`, `review`, `debugging`, `operations`, `configuration`, `analysis`, `migration`, `testing` (chains in `chain-composer/references/canonical-chains.md`). Add a secondary type if the work spans two. Ongoing observation is `operations` with MONITOR.
- **Reuse:** full at 80% or more (skip it), partial at 40-79% (new skill on the existing reference), new below 40%. Check the inventory before marking anything new.
- **References and scripts needed.**

**Gate:** at least 2 subdomains, all classified.

### Phase 3: MAP

Directory `phase-3-map/`, schema `decision-record`. Draft a chain per subdomain from the canonical chain. It starts with ADR and ends with OUTPUT or REPORT. Fix a type mismatch with a bridge: COMPILE turns research into a corpus, AGGREGATE joins verdicts, VALIDATE turns an artifact into a verdict.

Annotate profile gates; do not hard-include them:

| Step | Profiles |
|---|---|
| APPROVE | work, production |
| GUARD + SNAPSHOT | work, production, for state changes |
| SIMULATE | production |
| NOTIFY | all except personal |

Mark a dependency on another domain with DELEGATE.

### Phase 4: PRODUCE

Directory `phase-4-produce/`, schema `orchestration-manifest`. Use one domain reference per domain. If an existing skill reference covers 70% or more, bind it; otherwise plan one new `{domain}-domain-knowledge.md`. Plan an overlay agent only if the user asked for one.

`content.md` is the Component Manifest:

```markdown
# Component Manifest: {Domain}

## Domain
- Name, description, operator profile, subdomain count

## Domain Reference Strategy
- Path: {skill}/references/{file}.md (bound | new), coverage, gaps
- Worker: general-purpose

## Subdomain Skills
### {name}
- Skill name: {domain}-{subdomain}
- Task type: {primary} (secondary: {type | none})
- Preliminary chain: ADR -> ... -> OUTPUT
- References needed, scripts needed, routing triggers
- Profile-gated steps, cross-domain delegates
- Confidence: HIGH | MEDIUM | LOW

## Shared Resources
```

## Confidence

| Level | Evidence |
|---|---|
| HIGH | Read in this repo or in official documentation |
| MEDIUM | Two independent secondary sources |
| LOW | Training data alone, or one weak source |

Mark a LOW claim `[UNVERIFIED]`, and say what would verify it. A subdomain that rests only on LOW claims needs a check before you scaffold it.

## Stop and ask when

- Only 1 subdomain exists: use the simple pipeline.
- 8 or more subdomains exist: agree on a first batch.
- Existing components cover 90% of the domain.
- Two subdomains have identical chains: merge them?
