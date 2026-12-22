# Codex Review Intent

Get a second opinion on a change from OpenAI's Codex CLI. You scope the review,
run Codex, and judge its findings before showing them. Codex reads the repo
itself, so never paste the diff into the prompt.

For flags, model settings, and errors, load `codex-review-cli-patterns.md`.

## 1. Scope

| Request | Scope |
|---|---|
| "my changes" | `--uncommitted` |
| "the last commit" | `--commit HEAD` |
| "this PR", "this branch", "everything" | `--base main` (or the PR's base) |
| A file, directory, or special focus | A custom prompt |

A custom prompt says what the project is, what the change is for, and what to
look at. Always name correctness, security, silent failures, and telemetry gaps
(uninstrumented error, fallback, retry, and bug-fix paths; missing secret
redaction), then the user's concerns.

## 2. Run

Send the output to a temp file with `-o`. Check the exit code and that the file is
not empty before reading it. On failure, report the error; do not retry in a loop.

## 3. Assess

Read the code behind every finding and mark it agree, modify (with your severity),
or disagree (with the reason). Codex output is a claim, not a verdict.

## 4. Report

List agreed findings by severity, then the disagreements with reasons, then
anything you found that Codex missed. Say which model ran. Delete the temp file.

## Bounded loop

When you run more than one round on the same change:

1. Give each finding a stable ID (`S1`, `S2`, ...) and track it as `fixed`,
   `disagree`, or `declined`.
2. Scope round 2 and later to open IDs and code changed since the last round.
3. Stop at 3 rounds, or 5 for security, auth, data-loss, or concurrency changes.
4. After each fix round, run `git diff --shortstat <base>`. Prefer deleting or
   narrowing code over adding helpers or options.
5. Take a dispute to the user after 2 replies. Reaching the cap is not approval.
