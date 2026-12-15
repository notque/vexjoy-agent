# Toolkit drift audit

`scripts/audit-factory-drift.py` runs every drift check in one pass and prints one report. It reads files and git metadata only. It never runs the scripts that docs mention: CLI flags come from each script's argparse calls, read with `ast`.

## Checks

| Check | Finds | Source |
|---|---|---|
| `path-refs` | Repo paths in skills/ code spans (`` `scripts/x.py` ``, `` `references/y.md` ``) that resolve nowhere | New in this script; resolves from the repo root, then each parent directory of the doc |
| `doc-links` | Broken markdown links in docs/, the root guides, skills/, hooks/, commands/ | `validate-doc-links.py`, both scopes |
| `cli-flags` | Script calls in skills/, agents/, commands/, docs/ whose flags or subcommands the script's argparse rejects, or whose script is gone | `validate-doc-commands.py` toolkit check, widened to docs/ |
| `doc-counts` | "N skills", "N scripts", and the README layer table against the filesystem | `validate-doc-counts.py` |
| `index` | SKILL.md files missing from skills/INDEX.json, index entries with no file, entries missing from the routing manifest | `validate-index-integrity.py`, `check-routing-drift.py` |

A check that crashes reports `status: error` with a reason; the other checks still run. Each check prints one telemetry line to stderr: `[audit-factory-drift] check=<name> status=<ok|findings|error> findings=<n> elapsed_ms=<ms>`.

## Path-ref reason codes

| Reason | Meaning | Fix |
|---|---|---|
| `folded` | A `references/x.md` written before the doc moved into a skill's references/; the file sits in `<doc-stem>/`, `<doc-stem>/references/`, or beside the doc | Rewrite to the suggestion. Inside the same skill, use the skill-relative form (`references/<doc-stem>/x.md`) |
| `same-name` | One tracked file elsewhere has the same name | Confirm the candidate is the file the sentence means, then rewrite to its full repo path |
| `missing` | Nothing matches | Repair the sentence, or delete it if it describes something retired |

Skipped before reporting: placeholders (`scripts/X.py`, `hooks/my-hook.py`, globs, `<name>`), gitignored paths (`agents/INDEX.local.json`), code inside fenced blocks, and allowlisted entries.

## Allowlist

`scripts/factory-drift-allowlist.txt` takes one `doc-glob :: target-glob :: reason` per line. Add an entry only for a path that is meant to be absent from this repo: a template example, a user's project file, or a history line that names a retired file. An entry that matches nothing is reported as `stale entry`, so remove it when its doc changes.

## Fix order

1. Run `python3 scripts/audit-factory-drift.py --json > /tmp/drift.json`.
2. Fix `index` and `cli-flags` findings first: they break routing and commands agents run.
3. Rewrite `folded` refs, then confirm and rewrite `same-name` refs, one skill at a time.
4. Count drift from files your branch adds: list the expected count change in the report. The coordinator updates README and docs counts once for the merged result.
5. Rerun with `--check` for the checks you touched until they report zero.

`--strict` exits 1 on any finding or errored check. Use it in CI only after the backlog is at zero; until then the audit stays advisory.
