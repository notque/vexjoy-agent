# Routing table maintenance

The routing tables are `skills/INDEX.json` and `agents/INDEX.json`. Both are generated from frontmatter. Edit the frontmatter, never the index: the next regeneration discards direct edits.

`hooks/posttooluse-sync-skill-index.py` regenerates the skill index after each SKILL.md edit. Run the steps below after bulk changes, deletes, or edits made outside the harness.

```bash
python3 scripts/generate-skill-index.py
python3 scripts/generate-agent-index.py
python3 scripts/validate-index-integrity.py    # missing files, duplicate triggers
python3 scripts/check-routing-drift.py --verbose   # skills absent from the routing manifest
python3 scripts/audit-trigger-ambiguity.py     # triggers claimed by several skills
```

If a generator fails, the error names the file. Fix its frontmatter and rerun. Field reference: `references/routing-table-updater/routing-format.md`.

## Resolve a trigger conflict

1. Make the narrower skill's phrase more specific. Keep the plain phrase on the skill most users mean.
2. Add a `not_for` line that names the other skill.
3. Do not solve it with `force_route`.

## Trim descriptions

A description can shrink to about 40 router-line tokens without loss when `routing.triggers` stays the same: the triggers carry the routing weight. In a trial, 11 trims kept the routing benchmark at 68/68. Check with `scripts/skill-sprawl-audit.py`.
