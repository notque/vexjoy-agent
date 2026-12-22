# Commit Intent

Make one commit per logical change. Commit only what was asked for.

## Phase 1: Validate

Read the repository's `AGENTS.md` for commit and branch rules, then run:

```bash
python3 ${CLAUDE_SKILL_DIR}/scripts/validate_state.py
```

It checks for a merge, rebase, or detached HEAD in progress, sensitive file
names in the changed files, the instruction file, and the branch. Exit 0 is
clean, 1 means issues, 2 means the check could not run. Never commit a file it
marks critical. On `main` or `master`, create a branch first.

## Phase 2: Stage

Stage files by name, never `git add -A` or `git add .`. Put unrelated changes in
separate commits. Then check what is staged:

```bash
python3 ${CLAUDE_SKILL_DIR}/scripts/validate_state.py --check sensitive-files --staged-only
```

## Phase 2.5: ADR decision coverage

Skip when the working directory has no `.adr-session.json`. Otherwise read the
ADR path from its `adr_path` field and run:

```bash
python3 ~/.claude/scripts/adr-decision-coverage.py --adr <adr_path> --json
```

The verdict is PASS, PARTIAL, or FAIL and is advisory. Report uncovered decision
points; the user can defer them.

## Phase 3: Commit

The repository's instruction file decides the message style. Without one, follow
the recent history.

- **This toolkit and personal repos:** one lowercase sentence in the past tense.
  Say what changed and why. No type prefix such as `feat:`, no trailing period.
  Good: `bumped memory limit to 20Gi to unblock wal recovery`.
- **Repos that use conventional commits:** `type(scope): description`.
- **Every repo:** no co-author, "Generated with", or session-link lines for AI
  tools. Keep human `Co-authored-by:` trailers.

Validate before committing:

```bash
python3 ${CLAUDE_SKILL_DIR}/scripts/validate_message.py --message "bumped the retry limit to survive slow mirrors"
```

`--style auto` is the default. It checks conventional format only when the
instruction file's `## Git Commit Style` section asks for it, or when most of the
last 20 subjects already use it. It skips the style check when that history mostly
starts with capitals. Force a style with `--style house` or
`--style conventional`. `--file` and `--stdin` also work. Exit 0 is valid
(warnings allowed), 1 is an error to fix, 2 is bad input.

If a hook rejects the commit, read its message and fix the cause. After a failed
pre-commit hook, no commit exists: stage the fixes and commit again. Do not amend.

## Phase 4: Verify

Confirm the commit with `git log -1 --stat` and check `git status --short` for
files left behind. Push only when the request covers it (`sync.md`).
