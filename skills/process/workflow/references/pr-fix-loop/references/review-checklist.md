# PR Fix Loop: Review Checklist

Load in Phase 1. Every applicable item is tested or marked N/A with a reason. A domain overlay adds its own items to the end of each list.

## Comment collection

Comments live on the PR's base repo. Resolve it from the PR URL, so the commands work from a fork checkout too:

```bash
REPO=$(gh pr view "$PR" --json url -q .url | cut -d/ -f4-5)   # OWNER/REPO of the base repo
gh api --paginate "repos/$REPO/pulls/$PR/reviews"          # bot overview and review bodies
gh api --paginate "repos/$REPO/pulls/$PR/comments"         # inline comments, with commit_id and path:line
gh api --paginate "repos/$REPO/issues/$PR/comments"        # conversation comments
```

On a GitHub Enterprise Server host, add `--hostname <host>` (the third field of the PR URL).

Write one file per PR, for example `pr-<n>-comments.md`, with each comment's source, `commit_id`, `path:line`, and status: open, fixed in `<sha>`, or invalid (reason in a local file).

A comment made on an older commit may already be fixed. Check it against the current head before acting.

## Render check

Judge what users see, not the config that produces it. Record the output before and after for the same input.

For a dashboard, load it in the real UI against live data, screenshot every panel, and compare each value with an independent source. For an alert, run the rule unit tests (`promtool test rules`) with the extra labels that production series carry, then evaluate the expression over the last 24 hours: would it fire now, and would that be noise?

## Edge cases

Every PR: existing installs keep working, no default shifts silently, other consumers of the module see no change, and every code path that reaches the change behaves the same. A paused path counts as live.

Observability changes:

| # | Case | What to check |
|---|------|---------------|
| O1 | Rollout and restart | Terminated pods still inside rate windows; counter resets on restart or OOM |
| O2 | Multiple installs | Two or more installs in one metrics backend; selectors and aggregation keep them apart |
| O3 | Absent series | Series missing at start; counters that only appear after the first failure |
| O4 | Failover-level failure | Every failover level failing at once, not just the primary |
| O5 | Shared charts | Other teams' installs use the same chart; defaults and value changes affect them |
| O6 | Peak shape | Message size and batch shape at peak volume, including volume from paused paths |

## Re-review rules

- Re-verify each claim in the PR body and in review comments against live data, read-only.
- Use paused-path data as the baseline, not today's reduced traffic.
- Quote the query and the number for every claim you confirm or reject.
