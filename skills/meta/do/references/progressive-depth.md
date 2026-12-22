# Progressive depth

Start at the shallowest depth that could work. Escalate on evidence, not to be safe.

| Classification | Start at | Meaning |
|---|---|---|
| Trivial | 0 Inline | The router answers or reads directly |
| Simple | 1 Quick | `quick --trivial`, 1-3 file edits |
| Medium | 2 Methodical, or 1 when scope is unclear | Domain skill with its full phases |
| Complex | 3 Pipeline, or 2 when it looks smaller | Plan, execute, review with several workers |

Any one of these escalates: more than 3 files need changes, tests show a deeper problem, an architecture question comes up, the
fix has side effects in other modules, or the approach is uncertain.

User wording overrides at any time: "go deeper" or "use full workflow" means level 2, "full pipeline" means level 3, "just fix it"
means stay, "start over deeper" means restart at the named level.

## Escalation Signal Format

A worker that hits a limit emits this block instead of returning degraded output:

```
[ESCALATION-NEEDED]
Current level: 1 (Quick)
Reason: 7 files need changes, estimate was 2
Recommended level: 2 (Methodical)
Work completed so far: fixed the primary file; 6 other references need the same update
```

The router re-dispatches at the recommended level. It copies current level, reason, work completed, and files touched into the
`prior_results` field of the new Task Spec. The next worker continues from there and does not start over.
