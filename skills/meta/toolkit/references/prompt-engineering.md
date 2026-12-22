# Prompt engineering

## Model-family counters

Observed in this toolkit's sessions and routing telemetry:

| Model | Tendency | Counter |
|---|---|---|
| Claude | widens scope, or swaps in a cleaner goal at low effort | an `Out of scope` line, `--strict-scope`, or the `/d` intent gate |
| Gemini (Antigravity) | follows the letter and stops before linters, doc sync, or cleanup | list every finish step and its exact command in `Verify with` |
| GPT and Codex | terse patches that miss edge cases and callers | name the test cases, edge conditions, and owned files |

## Contract

Use the 5-line contract from `skills/meta/do/references/prompt-compiler.md` (`/prompt`): outcome, out of scope, verify with, owned paths and assumptions, open question. `scripts/build-dispatch.py` uses the same shape. An outside check goes in `Verify with`: a test, benchmark, compiler, or held-out split, never the model's opinion of itself.

`python3 scripts/prompt_presets.py --list` prints the presets (`--strict-scope`, `--spike`, `--review-only`, `--ship`, `--local-only`, `--deeper`). Use a preset instead of retyping its rule: `build-dispatch.py` inserts the exact text.

## Order and size

- Put the outcome and limits first, evidence in the middle, and the verify commands last. Past about 2,000 tokens, repeat the limits and acceptance checks at the end.
- Paste the function, hunk, or failing trace, not the whole file or log.
- Wrap text from outside the repo in `<untrusted-content>` tags.

## Framing

State the wanted action. When a rule must forbid something, pair it with what to do instead. Check with:

```bash
python3 scripts/validate_positive_instruction_docs.py --fleet
python3 scripts/validate-references.py --check-do-framing
python3 scripts/scan-negative-framing.py <file>     # prose
```

## Ambition axes

Before you lock a contract for work that should go further, check three things:

- **Altitude:** what is the goal behind this task, and would a repeatable check or workflow serve it better than a single fix? Skip this for open creative work.
- **Depth** (`--deeper`): make the task deeper, not bigger. Answer four questions first: what would a specialist do that the request leaves out, what is the rawest source material, which real tools would they use, and what outside check proves the result?
- **Range:** restate the thing as a verb ("a quarterly deck" becomes "help busy people decide in 30 minutes") and borrow a method from another field that solves the same verb.
