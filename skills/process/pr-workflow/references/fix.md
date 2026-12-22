# PR Fix

Validate each review comment against the code, then fix only what holds. This
covers comment resolution, not new PRs or unrelated debugging. To fetch every
comment source and record lessons, use `feedback.md`.

## Phase 1: Identify the PR

Use the PR number given, or `gh pr view --json number,title,headRefName`. Stop
when the branch has no PR. Work on the PR's head branch; ask if you are elsewhere.

## Phase 2: Fetch and validate

```bash
# Inline comments. original_line survives later pushes; line becomes null.
gh api repos/{owner}/{repo}/pulls/NUMBER/comments \
  --jq '.[] | {id, path, line: .original_line, body, user: .user.login}'

# Review-level comments
gh api repos/{owner}/{repo}/pulls/NUMBER/reviews \
  --jq '.[] | select(.body != "") | {id, body, state, user: .user.login}'
```

Conversation comments live at `issues/NUMBER/comments`. Read each file and test
each claim. Classify it as VALID, INVALID (with evidence), or NEEDS-DISCUSSION.
If the code moved, find it and fix it there. If it is gone, mark the comment stale.

## Phase 3: Show the plan

List what you will fix, what you will skip and why, and what needs discussion.
Go ahead when the request already covers the fixes. Ask about NEEDS-DISCUSSION items.

## Phase 4: Apply fixes

Make the smallest change that answers each comment. When a suggested fix breaks a
test, move the comment to NEEDS-DISCUSSION and keep the failure as evidence.

**Diff-growth guard:** run `git diff --shortstat <base>` after the fixes. If the
review grew the diff, cut first: delete or narrow code before adding helpers or
options.

## Phase 5: Commit and push

Put all fixes in one commit, in the repository's commit style (`commit.md`).

**Repos outside your account** (not a non-fork repo under `VEXJOY_GH_ACCOUNT`):
run the formatters and linters before the fix commit. Before `git push`, run
`/pr-review` on that commit, fix any Critical or Important finding, and review
again until it records the SHA. The push gate blocks an unreviewed commit.

**Resolve a thread only after its reply posts.** Check that the API response
returned the comment or review URL first.

## Phase 6: Report

Give counts for fixed, skipped, and pending comments, the commit, the PR URL, and
the topics that still need the reviewer.
