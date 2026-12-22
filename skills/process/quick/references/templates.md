# Quick output formats

## Banners

Head each block with `QUICK [task-id]: <description>`, or
`QUICK --trivial: <description>` in trivial mode.

| Block | Lines |
|---|---|
| DISCUSS | Numbered questions that must be settled before planning |
| Inline plan | Numbered edits by file, one line of rationale, `Files:`, `Estimated edits: N` |
| Trivial summary | `Files edited: N`, `Commit: <hash> on <branch>` |
| Completion | Description, `Files edited`, `Commit`, `Flags` (or `base`), `Logged: STATE.md` |

## Commit Format

```bash
git commit -m "$(cat <<'EOF'
<subject>

Quick task <task-id>
EOF
)"
```

Write `<subject>` in the target repo's commit style: follow its `AGENTS.md`, else match `git log --oneline -10`.

## STATE.md Schema

Initial creation:

```markdown
# Task State

## Quick Tasks

| Date | ID | Description | Commit | Branch | Tier | Status |
|------|----|-------------|--------|--------|------|--------|
```

Row to append per task:

```markdown
| YYYY-MM-DD | <task-id> | <description> | <short-hash> | <branch> | quick | done |
```

After escalation from `--trivial`, use tier `trivial->quick`. For `--no-commit`,
write `skipped (--no-commit)` in place of the hash, here and in summaries.
