# Land through the merge queue

For a personal repo. With `.vexjoy-queue.json` on the target branch, `scripts/merge-queue.py` is the only writer to that
branch: no pull request, no merge commit, no direct push.

Without that file there is no queue yet. Rebase the branch on `origin/main`, run the full tests on that commit, and push it as
a fast-forward: `git push origin BRANCH:main`. Never force. Offer to add the file, with the repo's own test command as the gate.

## Steps

1. Commit on a branch in a worktree. Run the repo's local checks (`bash scripts/ci-local.sh --all` in vexjoy-agent).
2. `git fetch origin`, then read `git log origin/main..BRANCH` and the diff. Everything there will land.
3. `python3 ~/.claude/scripts/merge-queue.py submit --repo . --ref BRANCH`. It pins the commit: later commits need a new
   `submit`. Add `--core` for a change that must be tested alone; paths in the config's `core` list get that by themselves.
4. `python3 ~/.claude/scripts/merge-queue.py run --repo .`. Run it in the background when the gate is GitHub Actions.
5. Read the exit code and `status --repo .`.

| Result | Do |
|---|---|
| Exit 0, `landed` | Check that `origin/main` holds the `landed_as` commits. Then delete the branch and worktree (`cleanup.md`) |
| `bounced` | Read `reason`, fix the cause on the branch, commit, submit again |
| Exit 1, still `queued`, branch broken | `main` itself fails the gate. Fix `main` first with its own entry; do not blame the entries |
| Exit 1, still `queued`, gate timed out or did not run | Nothing was judged. Find out why, then `run` again |
| Exit 2 | Wrong use or a bad config. Read the message |

## Rules

- Landing needs the same grant as a merge ("land", "ship", "merge").
- Never push to the target branch around the queue, not even for a one-line fix.
- The gate and the `core` list come from the config on `origin`, so a change to them takes effect after it lands.
- Report the landed commits, any bounce with its reason, and what the gate did not cover.
