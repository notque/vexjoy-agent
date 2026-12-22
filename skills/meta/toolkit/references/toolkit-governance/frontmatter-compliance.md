# Frontmatter compliance

Template and field list: `references/skill-creator/skill-template.md` (skills) and `references/agent-creator/agent-frontmatter-template.md` (private overlay agents).

## What the checks enforce

| Check | Rule |
|---|---|
| `scripts/validate-skill-frontmatter.py` | Valid YAML, `name` matches the directory, `description`, `routing.triggers`, `routing.category`; `--strict` also checks `version`. Agent descriptions: at most 300 bytes, no `<example>` block |
| `scripts/validate_component_models.py` | `model` is `opus`, `fable`, or `inherit`, or absent. `haiku` only when the agent's `tools:` list cannot change files. `sonnet` only through an `EXEMPT_COMPONENTS` entry |
| the same script, on workflow scripts | No literal model string in `.js` or `.mjs` files under `skills/process/workflow/references/`, or in any that call `agent(`. Use `modelFor(role, modelOverride)` from `workflow-helpers.js`; roles are `gather`, `work`, and `lead` |

## `allowed-tools` restricts nothing on an agent

Claude Code reads `tools:` for agents and ignores `allowed-tools:`. An agent's `allowed-tools` only documents intent. `add-companion-skills.py`, `build-subagent-spec.py`, and `audit-tool-restrictions.py` read it. Put any read-only rule in the agent body, and never describe the list as enforced. Renaming the field to `tools:` would start enforcement, so do not do it without a request.

## Symptoms

| Symptom | Cause |
|---|---|
| Component missing from the index | YAML does not parse, often an unquoted colon in `description` |
| In the index but never routed | `routing.triggers` is empty |
| A reviewer changed files | `allowed-tools` did not stop it; the body lacks the read-only rule |

`routing.complexity` is a label. Nothing routes on it. Reuse `Medium`, `Medium-Complex`, `Complex`, or `Comprehensive`.
