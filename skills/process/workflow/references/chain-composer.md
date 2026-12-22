---
description: "Compose valid pipeline chains from the step menu per subdomain."
user-invocable: false
allowed-tools:
  - Read
  - Write
  - Bash
  - Grep
  - Glob
  - Edit
routing:
  triggers:
    - compose chains
    - build pipeline chains
    - chain composition
    - pipeline spec
    - compose pipeline
  pairs_with:
    - pipeline-scaffolder
    - domain-research
  complexity: Medium
  category: meta
---

# Chain Composer

Turn a Component Manifest into a validated Pipeline Spec JSON for `pipeline-scaffolder`. Start from a canonical chain and adapt it; do not compose from scratch.

### Phase 1: LOAD

Read:

- The Component Manifest: `content.md` from domain-research Phase 4.
- `pipeline-scaffolder/references/step-menu.md`: step families, compatibility, composition rules, profiles.
- `pipeline-scaffolder/references/pipeline-spec-format.md`: field definitions and enums.
- `chain-composer/references/canonical-chains.md`: the chain per task type.

**Gate:** at least 2 subdomains, and each `task_type` maps to a canonical chain. An unknown `task_type` stops the run: do not invent one. The profile is `personal`, `work`, `ci`, or `production`; if it is missing, use `personal` and say so.

### Phase 2: COMPOSE

For each subdomain, take the canonical chain and add only steps with a concrete reason:

| Condition | Change |
|---|---|
| Output has checkable syntax | `LINT` after `GENERATE` |
| Output must match an external spec | `CONFORM` after `GENERATE` or `LINT` |
| Needs another domain's pipeline | `DELEGATE` |
| `scripts_needed` has a validator | `VALIDATE` with `params.script` |
| `references_needed` has a template | `TEMPLATE` before or instead of `GENERATE` |
| Validation may need retries | `REFINE` with `params.max_refine_cycles: 3` |

Apply exactly the profile's gates from `step-menu.md`:

| Profile | Gates |
|---|---|
| personal | Remove `APPROVE` and `PROMPT`; `GUARD` has `params.checks: ["branch-not-main"]` |
| work | `CONFORM` after `GENERATE`; `GUARD -> SNAPSHOT -> EXECUTE -> VALIDATE` for state changes; `APPROVE` for changes that reach production |
| ci | Remove `PROMPT`, `APPROVE`, `PRESENT`; `NOTIFY` before the last step; `GUARD` checks tools, not permissions |
| production | `GUARD -> SNAPSHOT` before each `EXECUTE`; `SIMULATE` for large changes; `APPROVE` before dangerous ones; `PRESENT` before and after |

Each step is an object:

```json
{
  "step": "RESEARCH",
  "family": "research-gathering",
  "output_schema": "research-artifact",
  "consumes": "decision-record",
  "params": {},
  "profile_gate": null
}
```

`consumes` is null for ADR. For every other step it is the `output_schema` of the last non-transparent step: safety, interaction, and validation steps pass the data through. `profile_gate` is the lowest profile that needs the step, or null.

### Phase 3: VALIDATE

Write each chain to `/tmp/pipeline-{run-id}/chain-{name}.json` as a JSON array of `{"step": ..., "schema": ...}` objects, then run:

```bash
python3 ~/.claude/scripts/artifact-utils.py validate-chain /tmp/pipeline-{run-id}/chain-{name}.json
```

The script decides, not your reading of the chain. Fix and re-run, at most 3 times per chain, then stop and report. Validate every final chain again after the last edit to any of them.

### Phase 4: PRODUCE

Compute the ADR hash; the scaffolder checks it:

```bash
python3 ~/.claude/scripts/adr-query.py hash --adr {adr_path}
```

Write `/tmp/pipeline-{run-id}/pipeline-spec.json`:

- **Top level:** `pipeline_name`, `domain`, `adr_path`, `adr_hash`, `subdomains`, `shared_references`, `domain_reference`, `new_agent` (null), `reuse_agent` (`"general-purpose"`), `operator_profile`.
- **Per subdomain:** `name`, `task_type`, `description`, `chain`, `skill_name`, `pairs_with_agent`, `references_needed`, `scripts_needed`, `routing_triggers`.

Set `new_agent` only when the user asked for a private overlay agent. Write a readable `content.md` next to the spec, then the manifest:

```bash
python3 ~/.claude/scripts/artifact-utils.py create-manifest \
  --schema generation-artifact --step PRODUCE --phase 4 --status complete \
  --outputs content.md pipeline-spec.json --inputs component-manifest.md \
  --tags {domain} pipeline-spec
```

**Gate:** the spec parses, every chain is valid, and both ADR fields are set.
