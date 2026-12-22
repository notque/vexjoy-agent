# PR Cleanup

Delete a branch after its PR merged, or triage a pile of branches.

## Step 0: Worktrees first

Worktree agents (`isolation: "worktree"`) create local branches that block both
`git branch -d` and `gh pr merge --delete-branch`. For a read-only view of dirty,
unpushed, merged, and missing worktrees, run
`python3 ~/.claude/scripts/worktree-inventory.py`. Remove the one on your branch
with `git worktree remove <path>`. If that fails on uncommitted changes, report
it; do not force it.

## Delete one branch

1. Record the branch name before switching. Never delete `main`, `master`, or
   `develop`. If you are already on one, ask which branch to clean up.
2. Switch to the default branch and run `git pull --prune`. If
   `refs/remotes/origin/HEAD` is not set, run `git remote set-head origin --auto`.
3. Run `git branch -d <branch>`.
4. If git says "not fully merged", the PR was probably squashed or rebased.
   Check `git branch --format '%(refname:short) %(upstream:track)'`:
   - `[gone]`: the remote branch was deleted after the merge. Confirm the PR is
     `MERGED` and use `git branch -D`.
   - Not `[gone]`: it may hold unmerged work. Ask before using `-D`.
5. Report what was deleted and what remains.

## Delete all merged branches

Merged branches show in `git branch --merged <default>`. Squash-merged ones show as
`[gone]` in the format above. Remove their worktrees first, exclude the protected
names, and show the list. Ask when it holds more than three branches.

## Branch Triage (unmerged work)

When a repo has piled up branches, including unmerged ones, run `scripts/branch-triage.py`. It works on any git repo with an `origin` remote. Work missing from main gets a decisions check: keep it if it adds value, delete it if not.

```bash
python3 ~/.claude/scripts/branch-triage.py --repo PATH --no-judge            # free dry run: classes only
python3 ~/.claude/scripts/branch-triage.py --repo PATH --report R.json       # dry run with decisions
python3 ~/.claude/scripts/branch-triage.py --repo PATH --apply --no-judge --reuse-report R.json
```

Apply with `--no-judge --reuse-report` so the apply deletes exactly the plan the dry run showed; a tip missing from the report stays.

| Class | Rule | Action on `--apply` |
|---|---|---|
| PROTECTED | default branch, checked out in a worktree, open PR, commit in the last 3 days, `backup*`/`keep*` name, `gh` unavailable (origin side), stale tracking ref | never touched |
| MERGED | tip is an ancestor of `origin/<default>`, equals a merged PR head, merging changes nothing (`git merge-tree`), or every commit ahead has a twin on main (same author time, subject, and `git patch-id --stable`, so rewritten history counts and an amended commit does not) | deleted |
| UNMERGED | the rest; decisions Choice asked in both option orders | `superseded`/`no_value` deleted; `salvage`, `unsure`, and unjudged kept |

- **Protection goes by name.** A reason on either the local or the origin copy protects both. A kept unmerged copy keeps the other copy too.
- **Decisions** (Gemini first) gets a capped evidence bundle per tip: the commits main lacks, per-file status (`already identical on main`, `file gone from main`), and a diff of only what main lacks. Sensitive files (`.env`, `*.pem`, `*.key`) send no diff, and text is redacted. An answer counts only when both option orders agree with top probability at or above 0.6. On Gemini both orders return identical probabilities (measured: the API is order-invariant), so there the reversal is not a second read. A screen delete also needs the "main lacks wanted work" Noul below 0.5, or the tip goes to the detail pass; there a delete is downgraded to unsure when that Noul is at or above 0.7. `--max-run-tokens` (default 50,000 billed tokens) caps one run. Tips over the cap stay unjudged and are kept. A later run with `--reuse-report` judges only the remainder.
- **Backup is mandatory.** The script runs `git branch -D` and leased `git push origin --delete` itself. The dangerous-command hook blocks those as Bash commands. Deleting merged and no-value branches is the script's job, so it writes a bundle of every ref it deletes to `~/cold/<repo>/branch-backups/<timestamp>.bundle` first (chmod 600, `git bundle verify`, and each ref checked with `git bundle list-heads`). It refuses `--apply` when `~/cold` is not the mounted volume. It deletes a ref only when the ref's tip still equals the bundled tip.
- **Restore.** The report (`<timestamp>-report.json`, chmod 600, next to the bundle) lists every deleted branch with its last subject, commit count, and a `git fetch <bundle> <ref>:refs/heads/<name>` restore command. It also has the salvage/unsure table to turn into PRs.
- **Production trees.** When the target repo's `AGENTS.md` forbids git commands in that tree, the script exits 3 before any git call. Run the triage in that project's dev clone instead.
- The script sets `nice` 10 itself.
