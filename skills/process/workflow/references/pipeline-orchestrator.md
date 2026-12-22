# Pipeline orchestrator

Create a new multi-component pipeline: research, compose, scaffold, integrate, test, improve.

Workers are fresh `general-purpose` agents told which skill reference to load. The repo ships no agents; create an agent file only when the user asks for a private overlay agent.

## Rules

- **Reuse first.** Run the `assessment` skill before scaffolding. If a skill reference covers 70% or more of the domain, bind it.
- **One skill per subdomain, one domain reference per domain.** Each component has one purpose.
- **Research in parallel** (default 4 workers). Sequential research lost 1.40 points in an A/B test.
- **Every worker gets the full context:** the complete component list, the discovery report or Pipeline Spec, and which skill loads which reference. Workers without it left orphaned components in 40% of test runs.
- **Scaffold only from chains that pass** `python3 ~/.claude/scripts/artifact-utils.py validate-chain`.
- **Integrate in the same session.** A pipeline without routing is dead code.
- Every skill lists `allowed-tools`. For overlay agents, check with `python3 ~/.claude/scripts/audit-tool-restrictions.py --audit`. Claude Code ignores the list for agents, so also state a read-only rule in the agent's body.

## Phases

A simple pipeline (one skill) runs phases 0, 1 (the `assessment` inventory only), 3, and 4. A domain pipeline runs them all. Update the ADR after each phase and read it again before each main decision.

| Phase | Name | Reference | Gate |
|-------|------|-----------|------|
| 0 | ADR | `adr-template.md` | ADR exists and is registered |
| 1 | DOMAIN RESEARCH | `domain-research.md` | Component Manifest with 2+ subdomains |
| 2 | CHAIN COMPOSITION | `chain-composer.md` | Pipeline Spec JSON; every chain validated; `adr_path` and `adr_hash` set |
| 3 | SCAFFOLD | `pipeline-scaffolder.md` | All files exist at their paths |
| 4 | INTEGRATE | `toolkit` skill, Routing Tables mode | Every skill is in `skills/INDEX.json` |
| 5 | TEST | `pipeline-test-runner.md` | A result per subdomain |
| 6 | RETRO | `pipeline-retro.md` | Generator fixes applied, or none needed |

**Phase 0.** Write `adr/pipeline-{name}.md` with Status, Context, Decision, Component Manifest, Constraints, Consequences, and Test Plan. Then register it, which writes `.adr-session.json`:

```bash
python3 ~/.claude/scripts/adr-query.py register --adr adr/pipeline-{name}.md
```

No hook injects the ADR into workers. Get the part a worker needs with `adr-query.py context --adr <path> --role <role>` and put it in the prompt.

**Phase 3.** Always run the scaffolder for a domain pipeline: calling `toolkit` directly skips the ADR hash check. Hooks go to a worker that loads toolkit's `hook-development.md`; write scripts directly.

**Phase 4.** Put triggers in each skill's frontmatter, run `python3 scripts/generate-skill-index.py`, and add the domain reference to each skill's Reference Loading Table. Then check that no component is unreferenced. New skills and hooks load only after a session restart: tell the user.

**Phase 6.** Do not edit a generated file to fix a failure. Fix the generator, then regenerate.

## Failures

| Failure | Fix |
|---|---|
| `validate-chain` type mismatch | Insert the missing step, or return to the canonical chain |
| ADR hash mismatch | The ADR changed after composition. Recompute with `adr-query.py hash --adr <path>` and compose again |
| Fewer than 2 subdomains | Use the simple pipeline |

## Ask the user when

- An existing pipeline covers 80% or more of the request: extend it, or create a new one?
- A trigger conflicts with a force-route.
- The pipeline needs more than 5 new components.
- The domain boundary is unclear.
- The work deprecates a component, or makes a hook block tool calls.
