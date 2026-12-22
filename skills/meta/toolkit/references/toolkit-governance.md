# Toolkit governance

Load this to edit a skill, change routing, manage an ADR, or check consistency across components.

| Task | Load |
|---|---|
| frontmatter audit, `allowed-tools`, model pins | [frontmatter-compliance.md](toolkit-governance/frontmatter-compliance.md) |
| hook registration, events, timeouts, output | [hook-standardization.md](toolkit-governance/hook-standardization.md) |
| ADR status changes and format | [adr-lifecycle.md](toolkit-governance/adr-lifecycle.md) |
| triggers, `pairs_with`, INDEX.json | `references/routing-table-updater.md` |
| a routing, measurement, or gate change | [router-ab-runbook.md](../../../../docs/router-ab-runbook.md) |

## Rules

- Read `docs/PHILOSOPHY.md` and the whole target file before you edit.
- Keep phase numbers, gate names, and headings that scripts or tests parse. Before you change one, grep `scripts/`, `hooks/`, `commands/`, and the tests for it.
- Fix every reference to a renamed or removed file in the same change.
- Keep ADRs uncommitted.
- When two components claim one trigger, or a component looks unused but is still referenced, list the consumers before you change it.

## Checks

```bash
python3 scripts/validate-skill-frontmatter.py skills/<category>/<skill>/SKILL.md
python3 scripts/validate-references.py --check-skill-paths
python3 scripts/validate-references.py --check-skill-calls
python3 scripts/validate-references.py --check-placeholders
python3 scripts/validate-references.py --check-do-framing
python3 scripts/validate-references.py --check-size          # 500-line limit
python3 scripts/validate-index-integrity.py                  # phantom entries, duplicate triggers
python3 scripts/audit-skill-content.py --root skills/<category> --severity high
python3 scripts/audit-factory-drift.py
```

`audit-skill-content.py` globs `<root>/*/SKILL.md`, so point `--root` at the category directory.

For an overlay agent, run `python3 scripts/validate-references.py --agent <name> --agents-dir private-agents`.

Report what you checked, each result with its evidence, and each issue with its fix.
