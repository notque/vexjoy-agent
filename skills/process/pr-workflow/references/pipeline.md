# PR Pipeline

Take a change from the working tree to a merged PR: selective staging, risk-selected review, CI or local test proof, and cleanup.

### Phase 0: CLASSIFY REPO

**Goal**: Determine repo type to apply the correct review and merge policy.

```bash
# Detect repo type using the classification script
REPO_TYPE=$(python3 ~/.claude/scripts/classify-repo.py --type-only)
```

| Repo Type | Review Policy | Merge Policy | Step Execution |
|-----------|--------------|--------------|----------------|
| `protected-org` | Risk-selected review plus organization requirements | **Create PR, report URL, stop** — merge is handled by org reviewers. | Use existing authorization; honor explicit repository approval requirements |
| `personal` | Risk-selected review; follow up only on changed or unresolved scope | Create PR after review passes, then merge without asking once local tests pass (owned repos) or CI passes (forks), and clean up (Phase 7) | Auto-execute steps normally |
| `other` or `unknown` | Risk-selected review plus the repository's own contribution rules | Push, open a PR, or merge only when the user asked for that step | Stop before each step the request does not cover |

Use existing authorization for commit, push, and PR creation. Ask only for an uncovered action or an explicit applicable repository requirement.

"Owned repos" here means non-fork repos under your configured GitHub account (`VEXJOY_GH_ACCOUNT`, set by `install.sh`).

### Phase 0.5: PREFLIGHT

Stop with a specific message when a merge or rebase is in progress, `gh auth status` fails, or the project has a test suite and nothing shows it ran on these changes. On `main` or `master`, create a branch.

### Phase 1: STAGE

Read the repository's `AGENTS.md`, then stage by name as `commit.md` describes. If the change spans 30 or more files or several unrelated features, suggest a split.

### Phase 2: REVIEW

**Repos that are not owned repos:** do Phase 3 (COMMIT) first, then complete "Review Before Push" in `../SKILL.md` until `/pr-review` records the SHA. Push (Phase 4) only after that, and skip Phase 4b.

**Owned repos:** classify risk and use the lanes in `pr-risk-policy.md`. Review the staged diff directly for routine changes. For substantial changes, choose specialists with `right-size-review.py`. Flag error, fallback, retry, and bug-fix paths that emit no telemetry. Keep required high-risk review and operator sign-off.

Assess findings before fixing them. Fix confirmed issues, stage the fixes, and rerun affected checks. Blocking correctness and security issues prevent merge. Repeat review only for new changes or unresolved concerns.

### Phase 2b: Optional cross-model review

Use `codex-review.md` when requested or when a second model can resolve a concrete uncertainty. Do not repeat review already done on that scope. If Codex is unavailable, report it and continue.

### Phase 3: COMMIT

Follow `commit.md` Phases 2.5 to 4. The repository's `AGENTS.md` sets the message style. Here that is one lowercase sentence in the past tense, with no type prefix and no trailing period. Validate it with `validate_message.py --message "..."`.

### Phase 4: PUSH

Never push directly to `main` or `master` without explicit authorization.

If your authorization stops at Push and a PR already exists, run the auto-merge check in `../SKILL.md` ("Authorization Tiers") first.

```bash
git push -u origin "$(git branch --show-current)"
```

If a hook blocks this or any later command, report its message and stop; only the user can authorize an override.

### Phase 4b: REVIEW-FIX (owned repos)

Reuse Phase 2's review and look only at changed or unresolved scope. There is no fixed number of rounds: exit when clean, and report what stays unresolved. Use a new commit when anyone else has seen the earlier ones. Otherwise you may amend the tip this workflow pushed and use `git push --force-with-lease`; stop if the lease fails.

### Phase 4c: RETRO (toolkit repo only)

Run this only when the project root has both `agents/` and `skills/`.

For each finding that Phases 2 and 4b fixed, edit the component that should have prevented it, in this PR. Generalize from the bug to its class ("validate all CLI inputs", not "validate names in one function").

| What failed | Edit |
|---|---|
| A skill's method or reference missed it | `skills/<category>/<name>/SKILL.md` or its reference |
| The router picked wrong | `skills/meta/do/` or the skill's `routing` frontmatter |
| A hook should have caught it | `hooks/<name>.py` and its test |

### Phase 4d: ADR VALIDATION (toolkit repo only)

Run `python3 ~/.claude/scripts/adr-status.py check` and fix its warnings; it exits 1 on any. `adr/` is gitignored, so these edits stay local.

### Phase 5: CREATE PR

Follow Step 5 of `sync.md`. Draw the body from planning artifacts when they exist (`task_plan.md`, review summaries, deviation notes): the goal goes into Summary, completed tasks into Changes, and rollback, deviations, and caveats into Notes. Otherwise use the diff and commit messages. Do not create planning files just for the PR.

In owned repos the local test run is the record: name the command, its exit code, and its test counts in Notes. In every other repo the Checks tab is the record.

**Protected-org repos**: After creating the PR, report the URL and **STOP the pipeline**. Do not wait for CI or merge.

### Phase 6: VERIFY (personal repos only)

**Owned repos:** run the project's full local test suite on the pushed head and merge once it passes, with exit codes and test counts as proof. GitHub Actions need not pass, start, or finish; wait for them only when branch protection requires them. If the repo has a script that runs the CI jobs locally (in vexjoy-agent, `bash scripts/ci-local.sh --all`), use it. A failing local test blocks the merge. `ci-merge-gate.py` applies this rule and logs each such merge.

**Every other repo (work orgs, forks):** wait for CI with `python3 ~/.claude/scripts/pr-wait.py --pr "$PR_NUM"` (or `gh pr checks --watch`). Watch every required check and review for the pushed head, not just the latest run. If a check fails, fix the cause, rerun affected local checks, push, and verify the new head. A status-only request permits reporting, not edits.

Before merging, run `git fetch origin` and `gh pr view --json mergeStateStatus,mergeable` to catch conflicts. Then merge personal-repo PRs without asking; a request to ship or finish already covers it:

```bash
gh pr merge --merge --delete-branch
```

- **"base branch policy prohibits the merge":** do not force it. Look at `gh pr checks`. If required checks are running or queued, run `gh pr merge --squash --delete-branch --auto` and watch until the state is `MERGED`.
- **Actions cannot start** (every job fails within seconds with no steps run): a queued merge never completes. Report that and stop.
- **Merge conflicts:** merge `origin/main` into the branch, resolve, rerun local tests, and push.

**HARD RULE**: Outside owned repos, merge a PR only after CI passes. The `ci-merge-gate.py` hook blocks `gh pr merge` while checks fail or are pending. When CI fails on an "unrelated" test, find the cause (a date-dependent fixture, a flaky test) instead of bypassing the gate.

With `--no-wait`, skip this phase and report the PR URL.

### Phase 7: CLEANUP

Skip while the PR is open, and for protected-org repos.

After a merge, remove the branch's worktree, switch to `main` and pull, then delete the local and remote branch and run `git fetch --prune`. After a squash merge, `git branch -d` refuses the branch. Confirm it holds nothing beyond the merged commit (`git diff <merged-sha> <branch>` prints nothing), then use `git branch -D`. Details: `cleanup.md`.

If the repo ships an installer for live tools (for example `./install.sh`), rerun it after pulling and confirm its dry run shows no changes.

**ADR status:** `adr-lifecycle-on-merge.py` marks an ADR completed and moves it when every implementation step matches a changed file. When it reports PARTIAL and the work is in fact complete, do it by hand: read `adr_path` from `.adr-session.json`, set the ADR's status to `Accepted`, move the file to `adr/completed/`, and delete `.adr-session.json`. These files are local-only.

### Worktree agents

A worktree agent (`isolation: "worktree"`) leaves a local branch that blocks `gh pr merge --delete-branch` and `git branch -d`. Whoever dispatched it runs `git worktree remove <path>` first. When you open a PR from a worktree, report its path so the caller can remove it.

## Options

| Option | Effect |
|--------|--------|
| `--skip-review` | Skip optional review; required repository checks remain |
| `--skip-codex` | Skip Phase 2b |
| `--draft` | Create a draft PR |
| `--no-wait` | Skip Phase 6 |
| `--title "..."` | Override the generated title |
| `--files "pattern"` | Stage only matching files |
