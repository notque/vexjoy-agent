# jev-route.py design and measurements

`scripts/jev-route.py` is an eval tool. `/d` ran it until version 4.0.0; `/d` is now an intent check followed by `/do`,
so no live route calls it. The eval drivers (`scripts/jev-eval.py`, `scripts/jev-eval-live.py`,
`scripts/router_attachment/run_eval.py`, `scripts/golden_eval/run_routing.py`) still do. Load this file when you run or
read those evals.

## Why the pick moved to the session

The earlier design asked Jev two questions per request: a wide rank over the
catalog, then a shortlist rerank with a fits threshold. Every Jev answer saw
only a truncated catalog slice, and about a quarter of requests fell back to
`/do`.

A paired measurement on `scripts/routing-ab-corpus.json` v1.5 (269 rows) found
the Jev pick below `/do`'s rule text applied by a model. Both arms got the same
repo facts for the 91 rows recorded with a workload, and each arm ran twice.

| Arm | Pair correct (run 1 / run 2) | General-purpose or null picks |
|---|---|---|
| Jev two-stage pick (`/d` before v3) | 146 / 146 | 67 / 69 |
| `/do` rules, model pick (proxy) | 172 | 55 |
| Session pick plus Jev attachments (this design) | 178 / 178 | 70 / 66 |

The structural cause: the pick needs the whole manifest and the cross-rule
reading of the routing rules together. A model reading `/do`'s text does that. Per-question Jev
calls over a shortlist cannot.

Paired change against the previous `/d`, counting a row only when both runs of
an arm agree: 38 rows recovered, 10 lost, McNemar p < 0.001. Against the `/do`
proxy, 23 rows only this design got right and 17 only the proxy did (p = 0.43).

Lost rows fall in three groups:

| Group | Rows | Cause |
|---|---|---|
| Sibling-skill choice | 61, 133, 211, 214, 245 | The pick chose a close skill (`review` for `assessment`, `workflow` for `domain`, `assessment` for `docs-sync-checker`). The agent was right. `/do` makes the same choice on 133, 211, and 214. |
| Out-of-catalog request | 21, 78 | The pick returned `general-purpose` and `workflow` for a request no catalog entry covers. Gold wants a content or no-op route. |
| Weak gold | 34, 123, 129 | Gold is `content`, or no pick at all, and a defensible `writing` or `research` pick scores wrong. |

### Held-out follow-up (not a gate)

A second set of 67 real requests from 11 repos, labelled before any router ran, scored the new `/d` at 42 and `/do` at 46 on rows right in both of two runs (Sonnet for both; means 44 and 49). The rows carried no repo facts, so `/d` had no `JEV_RESULT.project`; `/d` picked `general-purpose` more often on read-only Go questions. The corpus result above stays the basis for the change.

## Attachment evidence (prepare)

One batched evaluation of 11 Nouls. State: the request, plus project facts
(languages, frameworks, datastores, names only) when a repo is known.

| Group | Nouls | Used for |
|---|---|---|
| Signals | `tests_requested`, `research_needed`, `comprehensive_review`, `local_only`, `objective_loop_worthy` | `SIGNAL_SKILLS` in `jev-route.py` and the complexity derivation |
| Domain | `programming`, `frontend`, `testing`, `decisions`, `research` | Attach the domain skill when the score is 0.6 or higher |

`_noul` accepts a score only inside 0 to 1 and treats anything else as
missing. A Jev failure or a malformed answer sets `error`, leaves the evidence
empty, and routing continues.

Measured on the corpus: p50 549 ms, p95 666 ms, mean 820 input and 210 output
tokens per call.

The measurement ran on the `jev-latest` alias, which pointed at `jev-1.13.0`. TypeSafe moves the alias to `jev-1.14.0` about a week after its 2026-10-14 release. Rerun the `d-prepare` arm (see "Re-running the measurement") after the move before trusting the 0.6 attachment floor, and read `model` in each response to see which version answered.

## Attachment policy (finalize)

`_attachments` builds `attach` in this order and stops at three skills: the
pre-route stack, the domain floor (the decision's own `stack`: the domain skill
the session named beside a methodology skill, which before plans/009 rode on
the specialist agent pick through `DOMAIN_SKILL_BY_AGENT`), domain Nouls at 0.6
or higher by score, then `SIGNAL_SKILLS`. Names outside the live manifest drop
out. The worker is `general-purpose`; there is no owning-agent default.

## Re-running the measurement

```bash
python3 scripts/jev-eval.py --out-dir <fresh-dir> --workload-dir <name>=<dir-with-requirements.txt>
python3 scripts/router_attachment/run_eval.py --router d-prepare --out <fresh>/d-prepare.json
python3 scripts/router_attachment/run_eval.py --router d-model --jev-results <fresh>/d-prepare.json --out <fresh>/d-model.json
```

Run each arm twice. A rerun with unchanged code changes the pick on about 11%
of rows, so count a row as changed only when both runs agree.
