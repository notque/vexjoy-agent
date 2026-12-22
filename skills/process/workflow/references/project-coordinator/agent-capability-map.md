# Task type to skill

Every worker is a fresh `general-purpose` agent. Its prompt names the skill below; the skill's Reference Loading Table picks the files.

| Task | Skill |
|---|---|
| Go, Python, or other code | `programming` |
| UI, components, browser work | `frontend` |
| Schema, migrations, queries, data analysis | `data` |
| Tests | `testing` |
| Diagnosis of a failure | `debugging` |
| Code, logic, or design review | `review` (`reviewer-code.md`, `reviewer-system.md`) |
| Security scan | `security` |
| Documentation and prose | `writing` |
| Skills, hooks, routing, toolkit files | `toolkit` |

- Finish schema work before you start the application workers that depend on it.
- A performance worker profiles read-only first and edits only after it has a measured hot spot.
- The worker that wrote a change never reviews it.
