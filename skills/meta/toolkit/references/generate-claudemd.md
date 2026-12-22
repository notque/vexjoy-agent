# Generate AGENTS.md

This writes `AGENTS.md`. The file keeps its old name for the `/generate-claudemd` command. Projects use `AGENTS.md` only: a `CLAUDE.md` in a directory or its parents makes Claude Code skip `AGENTS.md`.

## 1. Check for existing files

```bash
ls -la AGENTS.md CLAUDE.md .claude/CLAUDE.md 2>/dev/null
```

- **A `CLAUDE.md` exists:** move every rule it holds into `AGENTS.md`, and drop an `@AGENTS.md` import line. Show the merged result, and delete the `CLAUDE.md` once the user confirms. Never leave both.
- **An `AGENTS.md` exists:** write to `AGENTS.md.generated` and show a diff. Never overwrite it.

## 2. Read the repo

Read the build file, CI config, linter config, and one or two tests. Take commands from the Makefile, `package.json` scripts, or CI, because they carry flags that a guessed command would miss. If the repo has no build system, say so.

## 3. Write

| Section | Holds |
|---|---|
| Overview | one line |
| Commands | build, test, lint, and check-everything, as the repo runs them |
| Conventions | only what the code and linter config do not show |
| Testing | framework, how to run one test, fixtures or services it needs |
| Pitfalls | what breaks, with the reason |

Add a section for configuration, databases, or an API only when the repo has a rule worth stating. Leave out directory maps and architecture tours: an agent reads those from the code, and they go stale. Leave out advice that fits any repo.

**Minimal mode** ("minimal agents.md"): overview, commands, and pitfalls. **Monorepo mode** (on request): one `AGENTS.md` per package, with the same merge rule.

## 4. Check

- Every path exists (`test -e`).
- Every command runs, or its target exists in the Makefile or `package.json`.
- No placeholder, secret, or generic advice remains: `grep -nE '\{[^}]+\}|TODO|FIXME|TBD' <file>`.
