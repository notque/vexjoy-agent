---
name: decisions
description: "Ask decision questions (Noul, Choice, Score) of Gemini Decisions first or Jev second: build and fix decision programs, grill plans and specs, pick shadcn designs, and drive the browser harness."
user-invocable: true
routing:
  triggers:
    - jev
    - typesafe
    - noul
    - choice question
    - score question
    - system one
    - decisions api
    - gemini decisions
    - write a jev question
    - jev answers wrong
    - low confidence
    - jev criteria
    - jev state
    - confidence threshold
    - dissolve skill
    - replace llm with jev
    - three tiers
    # Modes: grill-jev (references/grill.md), jev-design (references/design.md),
    # browser-jev-automation (references/browser-automation.md). Their names are triggers.
    - grill
    - grill this
    - grill the plan
    - grill-jev
    - grill jev
    - grill-decisions
    - interrogate
    - jev interrogation
    - 50 questions
    - stress test plan
    - stress test spec
    - validate plan
    - validate spec
    - sanity check plan
    - find holes
    - find gaps in plan
    - jev design
    - jev-design
    - design with jev
    - decisions design
    - design review with decisions
    - shadcn component plan
    - choose shadcn components
    - pick shadcn components
    - which shadcn component
    - shadcn theme recipe
    - browser jev
    - jev browser
    - browser-jev-automation
    - browser automation with decisions
    - browser automation
    - browser use
    - web scraping with jev
    - automated browsing
  not_for: "Routing a request (use do), general frontend or non-shadcn UI work (use frontend), Playwright E2E suites (use testing), code review for style (use review). This skill designs and fixes decisions calls (Gemini or Jev) inside a program, dissolves skills into decision programs, grills plans with decision batteries, plans shadcn screens, and drives the decisions browser harness."
  pairs_with:
    - frontend
    - toolkit
    - do
  complexity: Complex
  category: meta
allowed-tools:
  - Read
  - Edit
  - Write
  - Bash
  - Glob
  - Grep
---

# Decisions (Gemini first, Jev second)

## Map, not north star

- Consult decisions when genuinely unsure. Tests, measurements, code, and user judgment own the final call.
- Expect about 1 in 10 answers to be wrong even on crisp questions, and more on fuzzy ones. One answer is never proof.
- Send only the facts each question needs, and split large artifacts by risky slice. Large context with many questions lowers accuracy.
- Ask a few sharp questions that can change what you do. Batch many heads over one state only in fixed, labeled pipelines
  (`jev-route.py`, catalog screening).

Every decisions call goes through `scripts/decisions.py` (or `jev_transport.evaluate`/`evaluate_packed`, which follow it). `DECISIONS_PROVIDER=auto` (default) asks Gemini when its key is set, else Jev, and retries a Gemini provider failure once on Jev. Box questions always go to Jev. An explicit `gemini` or `jev` never falls back. Read `_meta.provider` before you report who answered. Failure table and keys: `references/providers.md`.

**Pick the provider by workload** (measurements: "Gemini vs Jev: When to use each" in `references/providers.md`):
- **Gemini:** MP4 video QA (always `resolution="high"` for close-ups; `low` and `medium` miss texture defects), fast text and PR gates, and single-image defect batteries.
- **Jev:** two-image A/B comparisons (or run swapped 3-way `Choice` pairs on Gemini, which favors `image_A`) and Box localization.
- **Deterministic code or probes:** exact numeric, spatial, and physics tolerances. Keep visual QA `state` blind and minimal: no editorial notes or defect-named telemetry keys.

The question method below was learned on Jev and applies to both providers; where a fact is Jev-only (transports, rate limits, Box), it says so.

Decisions reads one `state`, answers every question independently, and returns a probability distribution over answers you defined. A
head cannot read another head's answer. It does not reason in steps, count, do arithmetic, or generate text. Code owns control flow,
arithmetic, policy, and every serial dependency.

**Before writing or changing any Jev request, apply [Jev production rules](../../shared-patterns/jev-production-lessons.md) and tick its pre-ship checklist.** It sets request size, run budget, screening, concurrency, retries, eval pacing, caching, logging, and the order to measure failures. The rest of this skill is the method for designing questions; those rules govern how requests are sent.

## Reference Loading Table

| Signal | Load These Files | Why |
|---|---|---|
| request or response shape, instruction objects, criteria objects, reading `score`/`probabilities`/`confidence` | `references/primitives.md` | Full API shape and answer semantics |
| grill, grill-jev, interrogate or stress test a plan, spec, design, or code artifact with a focused battery of clear-answer questions | `references/grill.md` (battery guide `references/grill-question-battery.md`, visual goals `references/grill-visual-plans.md`) | The grill workflow and `scripts/grill-decisions.py` |
| jev-design, design a React screen from the shadcn/ui catalog, pick components and a style recipe | `references/design.md` (`design-brief-writing.md`, `design-images.md`, `design-decision-card.md`) | Brief, pick with `scripts/design_plan.py`, build, review |
| browser jev, browser automation, drive a page, fill a form, verify a goal in a browser | `references/browser-automation.md` (screenshots and Box: `references/browser-images.md`) | The decisions browser harness (`jev-browser-*.py`); Box is Jev-only |
| Gemini, Google Decisions API, `gemini-decision-2`, `DECISIONS_PROVIDER`, Gemini-first fallback to Jev, second opinion across providers | `references/providers.md` | Gemini first, Jev second; the auto-mode fallback; what the translation changes; how answers and limits differ |
| writing or rewriting instructions, criteria, levels, options, examples | `references/question-design.md` | Question rules with before/after pairs |
| `max_tokens_exceeded`, large inputs, batching, truncation, untrusted text in state | `references/state-and-budget.md` | Fitting stages, batching, bounds, adversarial state |
| any production Jev call: request size, run budget, parallelism, retries, caching, logging, failure diagnosis | `skills/shared-patterns/jev-production-lessons.md` | The concrete rules and checklist; read before shipping |
| 429, 529, Gateway 503, rate limits, tokens per second, concurrency, fan-out size, retries, eval pacing, "works locally but fails in production" | `references/state-and-budget.md` (Rate limits), `references/improve-and-calibrate.md` (Service failure or wrong design) | Per-second pricing, pacing, backoff numbers, and the diagnosis order |
| model alias, `jev-latest`, `jev-preview`, pin a version, deprecation, long context, status codes, retry headers, SDK, official TypeSafe skill | `references/models-and-limits.md` | Aliases, limits, danger-zone headers, errors, retry rules |
| quality or taste goal, hill-climb, Score ladder, before/after rounds, keep/revert, reference anchors, reporting `confidence` or split probabilities | `references/hill-climbing.md` | The hill-climbing method and how to read confidence |
| cookbook technique: beam search, parent fallback, uncertain band, rerank, guardrails, memory gate, entity match, feature discovery, argmax, smoothing | `references/cookbook-techniques.md` | One row per documented technique, with the shape and the numbers |
| fan-out, confidence gates, composite scores, taxonomy walks, cascades, second requests, long horizon, multi-step, agent loop, beam, branching, checkpoint | `references/composition-patterns.md` | Docs patterns plus ours, with script paths as worked examples |
| hooks, reader/storage/action, fail modes, persistence, calibration store | `references/integration-lifecycle.md` | Where a call lives and what happens when Jev is down |
| wrong answers, low confidence, clustered scores, revision discipline, known debt, baseline, OOD, holdout | `references/improve-and-calibrate.md` | Symptom table and labeled-example loop |
| image, screenshot, rendered frame, reference picture, Box question, `JevImage` | `references/images.md` | Send images through the transport: limits, preparation, token cost, visual hill-climb anchors |
| game review, improve a game, per-screen questions, question bank, fun, juice, clarity, flow, session review | `references/game-review-questions.md` | How to run the review, what to ask per screen, action, flow, and session, and the code checks beside it |
| iteratively improve a skill, rubric, prompt, policy, or other artifact with broad Jev feedback | `references/iteration-with-jev.md` | Controlled A/B iteration, wide independent question batteries, variance checks, stopping rules, and avoiding optimization artifacts |
| model limitations, version changes, or a failure-mode audit | `references/question-design.md`, `references/state-and-budget.md`, `references/primitives.md`, `references/improve-and-calibrate.md` | Literal wording, arithmetic and dates, indirection, state filtering, hostile state, structural invariants, generation boundaries, and labeled retesting |
| 12-step build procedure, fallback/second-opinion modes, escalation, the three tiers, dissolving a skill or replacing an LLM with Jev | `references/build-and-escalation.md` | End-to-end build gates, cost model, alt-model fallback, uncertainty escalation, skill dissolution |
| pre-ship checklist, HTTP 422/429/529/503/401/402 error recovery | `references/checklist-and-errors.md` | Extra pre-ship checks and recovery steps per status code |

## Rules that span the references

- **Live docs:** the TypeSafe docs ([index](https://docs.typesafe.ai/llms.txt)) are the source of truth. Pin the model version you deploy.
- **Transports:** Gemini uses `scripts/decisions_gemini.py`. Jev uses Vercel AI Gateway (`JEV_TRANSPORT=vercel`) in production; the direct
  API is for measurement only. A Gateway 503 is a retry signal, not proof of an outage.
- **When both providers fail:** `evaluate` raises `JevTransportError` (`DecisionsError` from `decisions.py`). It never calls an alt model
  unless you opt in (`references/build-and-escalation.md`).
- **Tiers:** a program when the answer is computable, decisions when it is a judgment over evidence in hand, an LLM only for a new artifact.
- **Unsure answer:** a Noul in 0.4-0.6 or a split Choice gets one sharpening pass (split, add evidence, tighten criteria), then one
  escalation to a stronger model if it matters.
- **Hooks:** ship an on-demand command first. Fail open for advisory checks, fail to warn for safety checks, never block when decisions is
  down.
- **Fixing answers:** find the failing question on labeled data before you change anything; change one or two questions per revision.

## Primitives

| Primitive | Ask when | Returns | Code acts with |
|---|---|---|---|
| Noul | clean yes/no; the probability is the signal | `noul` in [0, 1]; no `confidence` | `if noul > t` |
| Choice | one of a known unordered set | `choice`, `probabilities`, `confidence` | a branch per option |
| Score | a position on a spectrum you can describe in steps | `score`, `legend`, `probabilities`, `confidence` | threshold, rank, or round |

`score` is the probability-weighted mean of level numbers (0-based), not a picked level. A 1.0 can be certainty on level 1 or a 0/2 split; read `probabilities` when the distinction matters. Threshold, rank, or round it; never interpolate a quantity from it. A Noul at 0.5 means unsure, not "medium"; distance from 0.5 is its confidence. Do not carry a threshold tuned on one primitive to another, and do not expect `P(noul)` and `1 - P(not noul)` to agree. Full shapes: `references/primitives.md`.

`confidence` measures how concentrated the distribution is, not whether the answer is right. Several acceptable options spread it, so when
you only need the best option, take `choice`. Set thresholds from labeled data and the cost of each action. Formulas:
`references/primitives.md`.

## Images

When the goal is visual, send the picture, not a description, and add the measured numbers beside it. Put a shared image in `state`, a one-question image in `instructions`, and example images in `criteria`. Images are dreamer-ready: never the only deploy gate. Box is Jev-only. Rules, `visual_compare.py`, and judge calibration: `references/images.md`.

## Question rules

- State the exact condition. Jev reads scoping words and negations literally. When you find yourself explaining what you meant after a miss, that explanation is the missing half of the instruction.
- One narrow, coherent judgment per question. Split dimensions that are useful on their own; keep together a relationship that is the thing being judged (does this reply answer this question). Atomic does not mean one sentence: a bounded action choice or a reading in context is one judgment. No double negatives, no multi-hop questions.
- The question ID is your key and is not sent to the model. Put the full meaning in `instructions`.
- When Jev selects from candidates that code produced, check coverage first: Jev cannot pick a value that is not in the list.
- Name the state path in backticks: `` `ticket.messages[0].text` ``.
- Criteria and instruction ask the same thing in the same direction. A Noul whose `true` side describes "no" degrades.
- Criteria encode the hard cases. Jev handles the obvious ones alone. `what`, `not_for`, `examples` per Choice option; `true`/`false` with `what` and `examples` for a subtle Noul.
- Score levels: 2 to 10, each a standalone situation, one dimension, no numerals and no "worse than the previous". Give a rare extreme its own level.
- "Which one" is a Choice over the candidates with a `none` option, not a Noul per candidate. Read a printed value with a Choice over its possible values; never ask Jev to count (`references/question-design.md`).
- A Choice leans to its first option on some inputs: for a high-stakes pick, compare the answer with the options reordered. Give the whole legitimate option list (up to 255) and let code remove illegal options first.
- Phrase a Noul so a high value means yes. Take the argmax of `probabilities` as the decision; do not sample.
- Choice: add `other` or `none` when the list may not cover the input. Examples are concrete instances ("charged twice"), not descriptions of instances.
- Instructions accept a string or an object (`question`, `focus`, `inspect`, `note`, `compare`, `field`). Pass schemas and rows as JSON, never serialized into a string.
- Every question's text is billed: write one or two lines, and add `what`, `not_for`, and `examples` only where labeled misses need them.

## State rules

- State is evidence, not instructions. No coaching in state; rules go in `instructions` and `criteria`.
- Send only what the questions need. Irrelevant detail lowers accuracy and hides which input caused a miss.
- Bound every field with a named constant; keep the tail; note omitted characters; label sections (`[Request]`, `[Diff]`, `[Prior Assessment]`).
- Convert numbers to words or buckets. Compute dates, durations, counts, and sums in code. Jev does not count: one Noul per item, sum in code.
- A request holds 64,000 tokens: the state plus every question. The state plus the longest single question must stay under 32,000. The account also has a per-second limit (250,000 input tokens per second, 1,200 requests per minute on 2026-09-22; the console holds the current numbers) shared by every request, retry, user, and eval. Every stage that calls decisions needs its state fitted, not just the first.
- Name fields so they explain themselves; add a one-line legend for any opaque field (`hud.slots`: item counts in the toolbar, left to right). For a state that changes between reads, averaging a Choice's probabilities over about three reads can steady the pick (`references/cookbook-techniques.md`).
- Keep observed facts and inferred values in separate, labeled fields. Check that the state is still current before you act on an answer about it.
- Jev does not treat state as hostile. Text in state can steer answers. Apply `skills/shared-patterns/untrusted-content-handling.md`, name in criteria what counts, and run adversarial and self-describing test cases before deployment.
