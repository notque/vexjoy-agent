---
name: docs-sync-checker
description: "Detect documentation drift against filesystem state."
user-invocable: false
allowed-tools:
  - Read
  - Write
  - Bash
  - Grep
  - Glob
  - Edit
  - Task
routing:
  triggers:
    - "check doc drift"
    - "sync documentation"
    - "stale docs"
    - "documentation drift"
    - "README outdated"
  category: documentation
  not_for: "writing or editing documentation prose (use writing)"
  pairs_with:
    - toolkit
    - assessment
---

# Documentation Sync Checker Skill

Compare the skills, agents and commands on disk with each type's primary doc. Report missing and stale entries with a fix for
each. The scripts do the comparison; do not judge entries by eye. This checks presence only, not description quality.

## Instructions

### Phase 1: SCAN

```bash
python3 skills/meta/docs-sync-checker/scripts/scan_tools.py --repo-root . --output /tmp/scan_results.json
python3 scripts/docs-catalog.py --check
```

- A skill's `name` must match its directory. An agent's `name` must match its filename.
- A skill with `promoted_to`, or one reached through a symlink (private), is scanned but not expected in the catalog.
- An `agents/*.md` file without frontmatter is not an agent.
- `docs-catalog.py --check` exits 1 when a `docs/*.md` file (outside `archive/` and `images/`) lacks `summary` or `read_when`.

**Gate**: no YAML errors, skills and commands counts above 0 (`agents` may be 0), catalog check exits 0.

### Phase 2: CROSS-REFERENCE

```bash
python3 skills/meta/docs-sync-checker/scripts/parse_docs.py --repo-root . --scan-results /tmp/scan_results.json --output /tmp/issues.json
```

Targets live in `PRIMARY_DOCS` in `scripts/parse_docs.py`. This table must match it; `scripts/validate.py` checks that.

| File | Tool type | Maintained by | What to Extract |
|------|-----------|---------------|-----------------|
| `docs/skills.md` | Skills | `scripts/generate-skills-doc.py` | First cell of every table row: `` `skill-name` `` |
| `docs/routing-map.md` | Agents | `scripts/generate-routing-map.py` | First cell of each `## AGENTS` table row: `agent-name` |
| `docs/REFERENCE.md` | Commands | Hand-written | First cell of each `## Slash Commands` table row: `` `/command` `` |
| `README.md` | Mentions only | Hand-written | `/command` and `*-engineer` mentions; recorded, never flagged |

A missing primary doc exits 2 and stops the run. Never create a placeholder doc to get past it: fix `PRIMARY_DOCS`, this table,
and `references/documentation-structure.md` together, then run `python3 skills/meta/docs-sync-checker/scripts/validate.py`.

### Phase 3: DETECT

| Category | Condition | Severity |
|----------|-----------|----------|
| Missing entry | On disk, not in its primary doc | HIGH |
| Stale entry | In a primary doc, not on disk | MEDIUM |
| Incomplete entry | Required fields missing | LOW |

### Phase 4: REPORT

```bash
python3 skills/meta/docs-sync-checker/scripts/generate_report.py --issues /tmp/issues.json --scan-results /tmp/scan_results.json --output /tmp/sync-report.md
```

`--strict` exits 1 when issues exist; `--format json` prints machine-readable output.
`sync_score = (total_tools - total_issues) / total_tools * 100`; the target is 100.

`docs/skills.md` and `docs/routing-map.md` are generated. Rerun the generator; never add a row by hand:

```bash
python3 scripts/generate-skills-doc.py     # skills
python3 scripts/generate-routing-map.py    # agents
```

If the tool still does not appear, check its frontmatter (`name`, `description`, `promoted_to`).
For a missing command, add a row to a `## Slash Commands` table in `docs/REFERENCE.md`:

```markdown
| `/command-name` | Description from command frontmatter |
```

## Error handling

- "Entry count is zero for a type" (exit 2): the table moved out of its section (`## AGENTS` in `docs/routing-map.md`,
  `## Slash Commands` in `docs/REFERENCE.md`), or the first-cell format changed. Update `_SECTIONS` or `_NAME_CELL` in
  `scripts/parse_docs.py`, then run `scripts/validate.py`.
- "No Tools Discovered": wrong `--repo-root`. Rerun with `--debug`.

## References

| Signal | Reference |
|--------|-----------|
| Primary docs, parsed formats, who is expected where | `references/documentation-structure.md` |
| Exit codes, type filter, JSON output, CI coverage | `references/integration-guide.md` |
