# Scope claims

Use scope claims when a worker runs under `--strict-scope` or when a fan-out sends two or more writers into one repository. A claim records the paths and globs one holder will edit. Claims live in the git common dir, so every worktree of the repository sees them.

## When to claim

| Situation | Action |
|---|---|
| `--strict-scope` worker, before its first edit | Claim the files and globs the outcome needs. |
| Fan-out dispatcher, after `check-scope-overlap.py` groups the tasks | Each worker claims its own scope at start; the dispatcher reads `list` to confirm. |
| Worker needs a file outside its claim | Run `check` first, then extend the claim if the path is free. |
| Work finished, merged, or abandoned | Release the claim. |

## Commands

Run from the worktree (`$SDIR` is the toolkit scripts directory, as in `skills/meta/do/SKILL.md`):

```bash
python3 "$SDIR/scope-claims.py" claim --holder "$BRANCH" --pid "$PPID" 'scripts/foo.py' 'skills/meta/do/'
python3 "$SDIR/scope-claims.py" check scripts/bar.py      # exit 1 when another holder claims it
python3 "$SDIR/scope-claims.py" list                      # live claims across worktrees
python3 "$SDIR/scope-claims.py" reconcile                 # changed files vs. this worktree's claims
python3 "$SDIR/scope-claims.py" release --holder "$BRANCH"
```

| Flag | Meaning |
|---|---|
| `--holder` | Defaults to `$VEXJOY_SCOPE_HOLDER`, then the current branch. |
| `--pid` | The claim ends when this process exits. In the Claude Code Bash tool, `$PPID` is the agent process. Without it, the claim ends at its TTL or on release. |
| `--ttl-minutes` | Default 120, maximum 1440. |
| `--enforce` | The post-Bash check adds a block decision on a violation. |
| `--allow-overlap` | Records the claim despite a collision; both holders then see the shared scope. |

`claim` exits 1 on a collision with another holder and writes nothing. Repeating `claim` as the same holder in the same worktree extends the claim and refreshes its TTL. Every command first prunes claims whose TTL ended or whose PID is gone.

Pattern rules: paths are repo-relative. A plain path also covers everything under it, a trailing `/` marks a directory, `*` and `?` stay inside one segment, and `**` spans segments. Absolute paths outside the repository and `..` segments are rejected.

## Multi-file mechanical refactors

A single-pass Python or shell script is the right tool for a mechanical edit across many files, such as a rename, an import rewrite, or a header update. Under `--strict-scope`:

1. Claim every path the script will write.
2. Run the script once.
3. Read the post-Bash `[scope-claims]` context. It lists each changed file outside the claim (`out-of-scope`) or inside another holder's claim (`claimed-by-other`).
4. Undo unintended edits yourself, or extend the claim when the file belongs to the task.

## Post-Bash check

`hooks/posttool-scope-claims-check.py` runs after each Bash call. It exits after cheap file reads unless this worktree holds a live claim. With a claim, it runs one `git status --porcelain -z` and compares the changed files with the claim.

- Files already dirty when the claim was made are baseline and stay quiet until they change again.
- Each advisory finding is reported once per file modification time.
- Default output is advisory context. A claim made with `--enforce` adds `decision: block` on every Bash call until the violation is resolved.
- The hook only reports. It never restores, reverts, or deletes files.
- Bypass: `POSTTOOL_SCOPE_CLAIMS_CHECK_BYPASS=1`.

## Telemetry and promotion

Each claim, collision, prune, release, and reconcile appends one JSON line to `<git-common-dir>/vexjoy-scope-claims/events.jsonl` (rotated at 512 KB). The hook also records a `scope_claims_violation` governance event per report.

Promote `--enforce` to the strict-scope default when `reason=violation` reconcile events recur on real runs and the reported files still reach commits. A run of `already-reported` reasons with no fix in between means agents read past the advisory.
