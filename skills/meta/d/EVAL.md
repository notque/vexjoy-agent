# EVAL: /d

Load only when you evaluate or redesign this skill. `/d` routes with `/do`, so route accuracy is `/do`'s eval
(`scripts/router_attachment/run_eval.py --router do-model`). This file covers the intent check.

## Intent check

`python3 scripts/router_attachment/intent_eval.py --out <fresh file>` runs 18 labeled restatements: faithful, too
narrow, added work, dropped constraint, and ambiguous. It checks them without a route, as `/d` does; `--with-route` adds
the recorded route.

| Run (2026-12-22, `gemini-decision-2`, 2 runs each) | Correct |
|---|---|
| No route (questions v4, what `/d` runs) | 17/18, 17/18 |
| With the recorded route | 17/18, 17/18 |
| Empty route under the v3 questions | 9/18, 9/18: every faithful restatement read as "route omits material scope" |

The no-route miss is `co-02`: a faithful restatement that the check wants clarified.

These cases test whether the check catches a bad restatement. They do not show how often `/d` prevents a wrong result
in real use. Nothing measures that yet.

## Gate cases (`scripts/tests/test_d_gate.py`)

| Case | Expected |
|---|---|
| No receipt, a stale one, or one for another intent | exit 2 with the check command |
| `clarification_needed` without `task_spec.clarification` | exit 2 |
| `review` with empty `gaps` | exit 2 with the issues |
| `unavailable` or `error` receipt | accepted |
| Same decision with and without `"router": "d"` | same output except the `router=d` token |
