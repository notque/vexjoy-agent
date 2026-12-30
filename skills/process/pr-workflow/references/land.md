# Land work in a personal repo

No pull request and no merge commit: tested commits go straight to the default branch, as a fast-forward.

## Steps

1. Commit on a branch in a worktree.
2. `git fetch origin && git rebase origin/main`. Use the repo's default branch if it is not `main`.
3. Read `git log origin/main..HEAD` and the diff. Everything there will land.
4. Run the repo's full tests on that rebased commit. Read the exit code and the test count.
5. `git push origin HEAD:main`. If origin refuses it, another change landed first: go back to step 2.
6. `git fetch origin`, and check that `origin/main` holds the commit. Then delete the branch and worktree (`cleanup.md`).
7. If CI runs on the default branch, watch that run. When it fails, fix it next, before other work.

## Rules

- Landing needs the same grant as a merge ("land", "ship", "merge").
- Never force. Never skip the tests because an earlier version of the branch passed.
- Landing is not deploying. A deploy needs its own request.
- Report the landed commit, the tests that ran, and what they did not cover.
