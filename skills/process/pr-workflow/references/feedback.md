# Process PR Feedback

Fetch every comment, test every claim, show one summary, then fix only what
holds. A reviewer's claim is a hypothesis.

## Phase 1: Fetch

Three endpoints hold feedback, and each holds different comments. Query all three:

```bash
gh api repos/{owner}/{repo}/pulls/NUMBER/reviews     # formal reviews
gh api repos/{owner}/{repo}/pulls/NUMBER/comments    # inline code comments
gh api repos/{owner}/{repo}/issues/NUMBER/comments   # conversation, where Claude and other bots usually post
```

If none returns feedback, say so and stop.

## Phase 2: Validate

Give each comment a verdict with evidence: VALID, INVALID, or NEEDS-DISCUSSION.
Trust, highest first: running code and tests, HTTP requests, search results,
reading source, the reviewer's word.

- "Unused": search the whole repo, including re-exports and dynamic references.
- "URL is wrong" or "future date": request the URL before believing it.
- "Performance": VALID only when measured; otherwise NEEDS-DISCUSSION.
- "Style": compare with the project's conventions.

Do not turn NEEDS-DISCUSSION into VALID to avoid asking.

## Phase 3: Summarize

Before any edit, show a table with file and line, claim, verdict, and action, plus
the count per verdict. Ask about the NEEDS-DISCUSSION rows: an answer can change
the VALID fixes.

## Phase 4: Execute

Fix the VALID items and verify each one. Commit, push, reply, and resolve threads
as `fix.md` Phases 4 and 5 describe.

## Phase 5: Learn

When a finding would help in a later review, record it. Skip this otherwise.

```bash
python3 ~/.claude/scripts/feature-state.py retro-record-adhoc TOPIC KEY "VALUE"
```

- `TOPIC`: the domain, such as `go-patterns` or `code-review-patterns`.
- `KEY`: a kebab-case id, such as `reviewer-false-positive-unused-reexport`.
- `VALUE`: one or two specific sentences. "Reviewers flag fmt.Errorf wrapping but
  the org convention is errors.New" is worth recording. "Reviewers are sometimes
  wrong" is not.

It writes to `~/.claude/learning/learning.db` (or `$CLAUDE_LEARNING_DIR`), never
to the repo. A nonzero exit means the record was not saved.
