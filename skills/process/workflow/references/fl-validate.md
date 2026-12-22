# Feature validate phase

Run the quality gates on the implemented feature. Phase 4 of design > plan >
implement > **validate** > release.

## Phase 0: PRIME

1. Read the repository AGENTS.md; it may override the gate commands.
2. Confirm the phase is `validate` and `implement` is complete:
   ```bash
   python3 ~/.claude/scripts/feature-state.py status FEATURE
   ```
3. Load the artifact from `.feature/state/implement/`. If it is missing, stop.
4. Load context:
   ```bash
   python3 ~/.claude/scripts/feature-state.py context-read FEATURE L1 --phase validate
   ```

## Phase 1: EXECUTE

- Run the repository's documented tests, lint, and type checks. Paste each exit
  code and the test count. A pass over zero tests proves nothing.
- Run the full suite and compare it with the state before implementation. A new
  failure is a regression and blocks release.
- Check each success criterion in the plan and any custom gate in the design.
- Run a security scan or a benchmark only when the user asked for one.

## Phase 2: REPORT

Report each gate as PASS or FAIL with counts, then one verdict. The verdict is
never PASS when a gate failed.

| Verdict | Next |
|---|---|
| PASS | Checkpoint |
| NEEDS_FIXES | Back to implement with named fix tasks. This phase does not fix code |
| BLOCK | Explain what blocks and stop |

## Phase 3: CHECKPOINT

```bash
echo "VALIDATION_REPORT" | python3 ~/.claude/scripts/feature-state.py checkpoint FEATURE validate
python3 ~/.claude/scripts/feature-state.py advance FEATURE   # PASS only
```

Next: the release phase.
