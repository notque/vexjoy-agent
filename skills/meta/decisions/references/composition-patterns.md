# Composition patterns

Questions in one request never see each other's answers. Batch the independent heads that can change an action, and omit the rest: every
question's text is billed. Make a second request only when code cannot build it without the first answer.

## Pick the shape

Name the shape of the problem first. The shape decides what code does, what Jev does, and how many requests a run costs.

| Shape | Signs | Build |
|---|---|---|
| Decide from history | labeled outcomes exist; signals are computable from data | Code builds a correlation table and writes rules for the sure units. Jev judges the residual the rules leave undecided. |
| One document, many properties | review a file, grade a draft, check a diff | One request per document: the state once, every independent, action-changing question once. Stages are code thresholds over that one answer set. A second request carries only evidence the first lacked. |
| Pick from known options | route a request, classify an error, choose a template | Code produces the candidates. A cheap wide Choice ranks them; a second Choice reranks the shortlist with full detail; a confidence gate decides act, confirm, or hand off. |
| Many items, same question | rank comments, filter tool results, triage files | Code decides the obvious ends. The middle goes in one request as short per-item Nouls. Code counts and sums. Past about 50 items, or when one run would spend more than about 50,000 tokens, build a cascade instead: stage 1 asks one short fit Noul per item over compact state; stage 2 asks the full question set for the top survivors only. Do not fan the full question set out over every item in parallel. |
| Event stream | something to check on every tool call, reply, or commit | Build it as an on-demand command. Promote it to a hook after the four conditions in step 11. |
| Select, then copy | extract a value, pick a source span, recover structure | Code finds the candidate values or spans. Jev selects the intended one. Code copies or normalizes it. No text is generated. |
| New text needed | write, rewrite, plan, diagnose | First check whether "Select, then copy" fits. When it does not, an LLM writes. Jev grades the result against a rubric that has its own labeled set. |

## Pattern index

| Pattern | Shape | Worked example |
|---|---|---|
| Speculative fan-out | every branch's questions in one call, each stating its own premise ("if this is a refund request, ..."); heads are independent and cannot see one another's answers; code ignores unused heads and their uncertainty | `scripts/jev-browser-decide.py` |
| Confidence-gated routing | a floor below which nothing acts and a higher bar for high-stakes actions; paths act / confirm / hand off. Select both thresholds from labeled data and action costs | `scripts/jev-route.py` |
| Composite scoring | one Score per dimension, normalize by `len(criteria) - 1`, weights in code. Weighted sums suit preferences that offset one another; an "any serious violation" rule needs its own Noul per condition | |
| Domain attachment | one Noul per domain, attach above a 0.6 floor, code caps the count; Jev supplies evidence, code decides | `scripts/jev-route.py` |
| Taxonomy walk | one Choice per level; each option's criteria is its trimmed subtree; follow several branches when close | |
| Multi-Noul decomposition | split a compound goal into one Noul per clause; combine in code | |
| Cascade plus verification | one wide request per unit; code thresholds pick survivors. Send a second request when the first answer is needed to fetch evidence, build new state, or decide the next options; it carries only what the first lacked | |
| Bounded residual review | Jev handles most units, a fixed-answer reviewer checks benchmarked referrals; runner sends the same source-bound bundle with immutable provenance; code accepts only the declared answer schema | |
| Deterministic pre-filter | programs decide the obvious ends; Jev judges the middle | `scripts/jev-compact.py` |
| History injection | recent actions as "already taken, do not repeat" | `scripts/jev-browser-agent.py` |
| Beam over Choices | keep the best `K` paths by `prod(edge_p) ** (1 / decisions)`; one more question per path in the same request | `references/cookbook-techniques.md` |
| Parent fallback | below a confidence cutoff, report the broader parent label; no second call | `references/cookbook-techniques.md` |
| Uncertain band | a top probability under a cutoff (or a Noul in 0.30 to 0.70) becomes `uncertain` and goes to a person | `references/cookbook-techniques.md` |
| Checkpoint search | caller sets subgoals a few steps apart; Jev beam-searches between them with progress-comparison Choices; LLM only on a near-tie, missing answer, or stalled subgoal; a small ledger replaces raw history | `scripts/jev_search.py` |

## Choice picks, Nouls decide whether to pick

A Choice always returns a winner. Add one Noul per shortlisted option ("does this genuinely fit?") in the same call, and act only when
the winner's Noul also passes.

## Wide-then-narrow over a large catalog

When every unit of a large set must be considered (a product catalog, a tool list, a file tree), a cascade is also the throughput design. Stage 1 sends one short fit Noul per unit over compact state: a name and a one-line summary, shared rules in state once. Code keeps every unit above a recall-safe floor, capped at a shortlist (typically 20 to 40). Stage 2 sends the full question set (primary fit, exclusions, discovery heads) with full detail for the shortlist only. Every unit is still judged, so recall holds; only the survivors pay full price. Tune the stage 1 floor for recall on labeled cases: a unit dropped in stage 1 cannot be recovered in stage 2. Price both stages together with `scripts/jev-budget-check.py`; a full-detail fan-out over every unit usually fails the per-second check (`state-and-budget.md`, Rate limits).

## Bounded residual review

Use a stronger reviewer only after code and Jev have handled the obvious units, and only for a declared referral band. This is an exception to the normal rule against LLM review, not a second general-purpose judge. The runner gives the reviewer the immutable, source-bound evidence bundle Jev saw (plus explicitly declared new evidence if one was fetched), pins a fixed answer schema, and keeps the reviewer from drafting explanations or changing the evidence.

Before shipping, compare Jev-only and Jev-plus-review on a held-out split. Report: referral rate, accuracy/recall and false-positive lift on both all units and referred units, incremental cost per input KB and per corrected unit, p50/p95 added wall time, accumulated reviewer call time, timeouts, and declined referrals. Cap per-call spend, output, retries, and deadline in code. Keep the stage only when the marginal lift is worth those limits; otherwise improve Jev evidence or criteria instead.

## Tier instead of choosing a threshold

When two thresholds differ only in the cost of a cheap review, do not pick one: tier the list. A review list can use "likely" at 0.8 or more and "check" at 0.6 to 0.8, sorted by probability, with each tier's hit rate tracked. In one field case Jev's own pick (0.7, at 0.57/0.53, order-averaged margin about 2.0) was borderline, so code settled it. Pick a single threshold only when the actions differ in cost or risk.

## History injection and stall detection

Put a bounded action history in state as a plain list (`actions_already_taken`). Put the rule ("do not repeat an action listed in `actions_already_taken`") in the instructions: state holds facts, instructions hold the judgment. This keeps Jev from choosing the same action again. Fingerprint each observed state (hash of role:label:value); an unchanged fingerprint after an action means no effect, and repeated fingerprints are a cycle. Both end the loop in code with policy-defined limits. When an action had no effect and confidence was low, retry with the runner-up from `probabilities` rather than the same pick.

## Checkpoint search for long horizons

Many agent failures are branching failures, not reasoning failures: search cheap, branch wide, reason only when necessary. A per-step Jev pick judges the current snapshot, not the path. Per-step error compounds: 90% per step succeeds about 12% of the time over 20 steps. The request cap (about 4.5k tokens) also forces history compression that can drop a fact needed late. Checkpoint search shortens every judged horizon to a few steps.

**Use when** a task runs more than a few steps and a caller (an LLM or code) can name subgoals whose completion is observable in state. **Do not use when** the task finishes in a few steps (use the plain loop from History injection and stall detection), or when code cannot list candidate next states or return to a kept one (re-navigate, restore, or preview without acting).

1. The caller sets subgoals a few steps apart.
2. Between two subgoals, `beam_search` expands each kept state and asks one progress-comparison Choice ("which candidate state is closest to `subgoal`?", see `question-design.md`), not "is this action correct?". Code keeps the top `width` branches (default 3) and stops on `is_done` or `max_steps` (default 8). This is the Taxonomy walk beam applied to states instead of tree levels.
3. Escalate to LLM reasoning only when the top two scores fall within `margin`, an answer is missing or failed (treat it as unknown, not as a pick), or the subgoal is not reached within `max_steps`. The LLM may pick, re-plan the subgoal, or stop.
4. Send a `TaskLedger` in state instead of raw history: goal, current checkpoint, facts, and dead ends. Facts survive compression; dead ends feed the do-not-repeat rule from History injection.

```python
ledger = TaskLedger(goal=goal)
result = checkpoint_search(start, subgoals, expand,       # expand(state) -> candidate states
                           is_done_for=reached,           # subgoal -> is_done(state)
                           width=3, max_steps=8,
                           escalate=ask_llm, ledger=ledger)
```

Worked example: `scripts/jev_search.py`. Measure against per-step picks bucketed by task length before adopting (`references/browser-automation.md`, Long tasks).

## Labels, preconditions, taxonomy

- **Label over index:** Jev picks by meaning. `link:Dashboard` survives a re-render; `element_3` does not. Expand each `<select>` option
  as its own Choice entry (`select_option:Region:US-East`) and map back in code.
- **Classify first:** a `goal_feasibility` Noul on the first observation catches error pages, login walls, and empty states.
- **Taxonomy walk:** trim large subtrees to direct children and a sample of leaves. Ask all frontier nodes in one request.
- **Missing answers** in a pre-filter default to keep.
