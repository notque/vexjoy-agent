# ADR template for new components

ADRs live in `adr/`, which is local-only and gitignored. Name the file `adr/NNN-slug.md` with the next free number. Also create `adr/{component}.md` that points to it: the creation gate looks for the component name.

```markdown
# ADR-NNN: {Title}

## Status
Proposed | Accepted | Implemented | Superseded by ADR-MMM

## Date

## Context
{Problem, with file:line evidence}

## Decision
{What will be done}

## Alternatives Considered
{Each option and why it lost}

## Affected Files
{Scope boundary: a file not listed here is out of scope}

## Consequences

## Implementation Notes

## System Integration
{Mandatory for a new component: what triggers it, what loads it, what it pairs with, what it replaces}

## Router Integration Checklist
- [ ] Triggers are in the component's frontmatter
- [ ] Index regenerated: `scripts/generate-skill-index.py` or `scripts/generate-agent-index.py`
- [ ] No trigger collision with an existing component
- [ ] `python3 scripts/routing-benchmark.py --verbose` passes

## Validation Requirements
{Runnable commands with the expected result}
```

For a hook, deploy in this order: create, sync, verify exit 0, register. Registering a broken hook can deadlock every prompt.
