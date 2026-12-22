# PR Sync

Detect the current state, then run only the steps it needs: branch, commit,
push, create the PR. Do not rebase or reorganize history unless asked.

### Step 0: Read AGENTS.md and Classify Repo

Read the repository's `AGENTS.md` first. Its branch, commit, and CI rules override the defaults here.

Then determine repo type:

```bash
REPO_TYPE=$(python3 ~/.claude/scripts/classify-repo.py --type-only)
```

**Protected-org repos**: Follow applicable organization requirements. Existing user authorization covers the requested commit, push, and PR creation; ask only when an action is not covered or an explicit repository rule requires separate approval.

**Other or unknown repos**: Follow the repository's contribution rules. Push or open a PR only when the user asked for it.

**Personal repos**: Use the risk-selected review lanes in `../SKILL.md` before creating the PR. Reuse review already completed for current changes.

### Step 1: Detect Current State

Check the current branch, uncommitted changes, unpushed commits, and any existing
PR (`gh pr list --head "$(git branch --show-current)"`). If the branch is behind
its remote, say so before pushing.

### Step 2: Create Branch (if on main)

Never commit directly to `main` or `master`. Create a branch named as `../SKILL.md` describes.

### Step 3: Stage and Commit

Follow `commit.md`: stage by name, block sensitive files, and use the repository's commit style. If nothing is uncommitted, go to Step 4.

### Step 3b: Review before push (repos outside your account)

For repos that are not non-fork repos under `VEXJOY_GH_ACCOUNT`, complete "Review Before Push" in `../SKILL.md` until `/pr-review` records the SHA. Only then go to Step 4. Skip Step 4b; this review replaces it.

### Step 4: Push to Remote

```bash
git push -u origin "$(git branch --show-current)"
```

Always push the current branch by name. `git push origin main` from another branch reports "up-to-date" and leaves your commits local, because git pushes the named ref. Afterwards, `git log origin/<branch>..HEAD` must be empty.

If the push is rejected because the branch is behind, run `git pull --rebase` on that branch and retry. Never use `--force`. If a hook blocks the push or PR creation, report its message and stop; only the user can authorize an override.

### Step 4a: ADR Decision Coverage

Skip when the working directory has no `.adr-session.json`. Otherwise run this once, before the review:

```bash
python3 ~/.claude/scripts/adr-decision-coverage.py --adr <adr_path> --diff-base main --human
```

On PARTIAL or FAIL, show the uncovered decision points and ask whether to proceed.

### Step 4b: Review and fix (non-fork repos under your account)

Use the risk-selected review lane in `../SKILL.md`. Reuse completed review; repeat only for new changes or unresolved findings. Fix confirmed issues and rerun affected checks. Document nonblocking unresolved issues in Notes; blocking correctness and security issues prevent merge.

Never amend commits that others have reviewed or share. You may amend only the tip that this workflow created and pushed, before external review, using `--force-with-lease`. Stop if the lease fails. Otherwise add a new fix commit.

### Step 5: Create or Update PR

If a PR exists for the branch, report its URL. Otherwise write the body to a file as "PR Body" and "Body Safety" in `../SKILL.md` describe, then:

```bash
gh pr create --title "$PR_TITLE" --body-file "$PR_BODY_FILE"
```

Write the title in the repository's commit style: a squash merge turns it into the commit subject. Add `--draft` when asked.

### Step 6: Post-Merge ADR Status Update

Only when the PR merged and `.adr-session.json` exists: follow "ADR status" in `pipeline.md` Phase 7. Read the path from the `adr_path` field.

### Report

Return the PR URL, what changed, the review result, and any unresolved issue. For protected-org repos, leave the merge to the organization's reviewers unless its rules authorize you.

If a branch cannot be deleted because a worktree uses it, see `cleanup.md` Step 0.
