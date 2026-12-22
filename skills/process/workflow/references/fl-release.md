# Feature release phase

Merge the validated feature through a PR and clean up. Phase 5 of design > plan
> implement > validate > **release**.

## Phase 0: PRIME

1. Read the repository AGENTS.md. Its conventions override this file.
2. Confirm the phase is `release` and `validate` is complete, then check the
   gate; exit code 2 means a person must choose:
   ```bash
   python3 ~/.claude/scripts/feature-state.py status FEATURE
   python3 ~/.claude/scripts/feature-state.py gate FEATURE release.merge-strategy
   ```
3. Stop if validation has not passed. There is no exception.
4. Load the design, plan, implementation, and validation artifacts.

## Phase 1: EXECUTE

1. Create the PR through the `pr-workflow` skill, targeting main. Never push to
   main. Build the description from the design (problem, chosen approach), the
   implementation artifact, and the validation report, in the repo's PR style.
2. Run Phase 2 only after the merge is confirmed; it deletes the worktree.
3. Bump a version, edit a changelog, or tag only when the user asks.

## Phase 2: CHECKPOINT

```bash
echo "RELEASE_NOTES" | python3 ~/.claude/scripts/feature-state.py checkpoint FEATURE release
python3 ~/.claude/scripts/feature-state.py complete FEATURE
```

`complete` force-removes the worktree and archives the feature state, so run it
last. When it fails it leaves the state in place; fix the cause and run it again.
Never edit state files by hand.

End with the PR URL and any review findings carried into the PR body.
