# SPEC: /d - intent check, then /do

Maintenance contract. Load only when you create, evaluate, or redesign this skill.

## Purpose

`/d` checks that the restated request matches what the user asked, then runs `/do`. Its value is preventing work the
user did not ask for and catching a wrong reading before any file changes. Everything after the check is `/do`.

## Invariants

1. The check runs first, on every request, before the pick. It needs no route.
2. `jev-intent-align.py` writes a receipt on every path, `unavailable` and `error` included, so a decisions outage never
   blocks. A receipt holds hashes and verdicts only, is scoped to the session, and lasts 6 hours.
3. `build-dispatch.py` with `"router": "d"` refuses without a receipt for the exact `request_verbatim` and `intent`, on
   a clarification without `task_spec.clarification`, and on `review` with empty `gaps`.
4. `"router": "d"` changes nothing else: the output is `/do`'s output plus the `router=d` marker token.
   `scripts/tests/test_d_gate.py` compares the two.
5. `/d` holds no routing rule, dispatch rule, or model table. Change those in `/do`.
6. Credential values are never passed as arguments, logged, printed, or persisted.

The gate lives in a script the model calls, not in a hook. Skipping the script skips the gate.

## Dependencies

- `scripts/jev-intent-align.py`, `scripts/jev_intent_align.py`: the check
- `scripts/d_gate.py`, `scripts/build-dispatch.py`: the receipt gate
- `scripts/jev_transport.py`: provider selection
- `skills/meta/do/SKILL.md`: everything after the check
