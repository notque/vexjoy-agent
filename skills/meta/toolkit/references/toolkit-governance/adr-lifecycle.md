# ADR lifecycle

ADRs live in `adr/`, which is gitignored. Never commit one. In code and docs, cite an ADR by name as local-only and never link to it.

`Proposed` -> `Accepted` -> `Implemented` -> `Superseded`, or `Rejected` from any state.

| To | Needed first |
|---|---|
| `Accepted` | Alternatives listed; consultation notes for a contested decision |
| `Implemented` | Validation criteria written while `Accepted`, each one a command or a checkable condition, and all met |
| `Superseded` | The number of the new ADR |
| `Rejected` | One line with the reason |

Do not delete an ADR. Supersede or reject it, so the next reader can see that the question was decided.

## Format

File name: `NNN-kebab-title.md`. Title: `# ADR-NNN: Title`.

`scripts/adr-status.py check` requires the headings `## Status`, `## Date`, and `## Context`. Also write `## Decision`, `## Alternatives Considered`, `## Validation Criteria`, `## Consultation Notes`, and `## Consequences`.

Status line: `Accepted — YYYY-MM-DD. Optional one-line summary.`

`hooks/adr-lifecycle-on-merge.py` reads the steps under `## Implementation` after a merge. When all match the merged files, it moves the ADR to `adr/completed/`.

```bash
python3 scripts/adr-status.py status
python3 scripts/adr-status.py check     # exit 1 on missing sections
```
