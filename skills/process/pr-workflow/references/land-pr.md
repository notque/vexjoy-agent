# Land a PR

Rebase an open PR on a pinned base, run the gate, push fork-safe, merge, and
verify. Use it for contributor PRs and any PR that needs a rebase before merge.

**End state:** `gh pr view` reports `MERGED`. `CLOSED` is a failure: reopen and
finish, or report why landing stopped. Locally you are on the base branch, up to
date, with the temp branch deleted.

### Step 0: Guardrails

Stop and ask when the working tree is dirty, the PR is a draft, `mergeable` is
`CONFLICTING`, or the head is on a fork with `maintainerCanModify` false (you
cannot push the rebase; the contributor must enable "Allow edits by maintainers").

### Step 1: Capture context

```bash
PR=<number-or-url>
gh pr view "$PR" --json number,title,state,isDraft,mergeable,author,baseRefName,headRefName,headRepository,maintainerCanModify
prnum=$(gh pr view "$PR" --json number --jq .number)
contrib=$(gh pr view "$PR" --json author --jq .author.login)
base=$(gh pr view "$PR" --json baseRefName --jq .baseRefName)
head=$(gh pr view "$PR" --json headRefName --jq .headRefName)
head_repo_url=$(gh api "repos/{owner}/{repo}/pulls/$prnum" --jq .head.repo.clone_url)
```

### Step 2: Audit an aging PR

- **Before rebasing,** read the base commits since divergence
  (`git log --oneline <merge-base>..<base>`) for conceptual conflicts: already
  solved in base, moved boundaries, two components doing one job, or a reverted
  fix. Choose `MODERNIZE`, `REWORK`, or `CLOSE` before pushing. Never close a PR
  without the user's approval.
- **When you take over a PR on a new branch,** keep human `Co-Authored-By:`
  trailers across squashes, do not defend the earlier agent's code, and recheck the
  source PR for updates before publishing.

### Step 3: Rebase onto a pinned base

The temp branch fixes the exact rebase target.

```bash
git checkout "$base" && git pull --ff-only
git checkout -b "temp/land-pr-$prnum"
gh pr checkout "$PR"
git rebase "temp/land-pr-$prnum"
```

Resolve only obvious conflicts; otherwise `git rebase --abort` and ask. Then
check the commits with `git range-diff <old-base>..<old-head> <new-base>..<new-head>`,
and run `python3 ~/.claude/scripts/check-rebase-contract-drift.py --upstream "temp/land-pr-$prnum"`.
For each `overlap`, run the contract-verification pass in
`../../../review/integration-checker/references/rebase-contract-drift.md`.

### Step 4: Fix, test, credit

Apply only the fixes needed to land. Add a regression test when a fix warrants
one. If the repo keeps a `CHANGELOG.md`, add an entry with `#$prnum` and
`thanks @$contrib`.

### Step 5: Quality gate

Run the repo's full gate: lint, tests, and any documented build. In vexjoy-agent
that is `bash scripts/ci-local.sh --all`. Every command must exit 0.

### Step 6: Commit

Skip this when Step 4 changed nothing. Stage by name and use the repository's
commit style (`commit.md`), for example:

```bash
git commit -m "fixed the empty-config crash in the loader (#$prnum, thanks @$contrib)"
land_sha=$(git rev-parse HEAD)
```

### Step 7: Push fork-safe

A dedicated remote targets the head repo, so one command works for forks and
same-repo branches. The lease needs the fetched tracking ref as its baseline:

```bash
git remote add prhead "$head_repo_url" 2>/dev/null || git remote set-url prhead "$head_repo_url"
git fetch prhead "$head"
git push --force-with-lease prhead "HEAD:$head"
```

If the lease fails, the contributor pushed. Fetch, read the new commits, and redo
Step 3 with them.

### Step 8: Merge

Remove any worktree on the branch, then:

```bash
gh pr merge "$PR" --squash --delete-branch    # or --rebase per repo convention
```

Never use `gh pr close`. When required checks block the merge, follow
`pipeline.md` Phase 6. Leave a failing PR open.

### Step 9: Verify

```bash
gh pr view "$PR" --json state,mergedAt,mergeCommit
```

The state must be `MERGED`. Post a comment through `--body-file` with the gate
commands, `land_sha`, the merge commit, and thanks to the contributor. Then return
to the base branch, pull, and remove `temp/land-pr-$prnum` and the `prhead` remote.
