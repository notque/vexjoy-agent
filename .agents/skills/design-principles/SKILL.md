---
name: design-principles
description: "Tradeoffs, defaults, and hard invariants for this repo. Use before you design or change a script, hook, gate, or skill here."
---

# Design principles

## Hard invariants

Break one only when the user says so. Name it when you refuse.

- **A gate fails closed.** A timeout, a crash, a missing tool, or zero tests run is not a pass.
- **A gate tests the exact commit that ships.** Any edit after the check needs the check again.
- **A claim is not evidence.** No script marks work done because an agent said so.
- **One writer.** Only the merge queue moves `main`. Two processes never share a file without a lock or separate files.
- **A safety hook lets the call through when it crashes; a landing gate does not.** A broken hook must not stop all work.
- **Standard library only** in `hooks/` and `scripts/`. No network or model call in a hook.

## Defaults

- A rule a program can check goes in a script, hook, or test. Prose is for judgment.
- Extend the script that owns the job before you add one. Delete what the new thing replaces in the same change.
- Hooks run on every tool call: import late, stay under 50 ms.
- State that must survive a kill: write a temporary file, then rename it.

## Tradeoffs

| Between | Take |
|---|---|
| Fewer false alarms or fewer misses | Fewer misses at the landing gate. Fewer false alarms in a hook, because people switch off a noisy one |
| Speed or proof | Proof for `main`. Speed inside a lane |
| General or small | Small. Add an option at its second real use |

State the choice, what it costs, and what result would change your mind.
