---
name: craft
description: "Refine an existing result in its real context, compare alternatives, correct the most consequential flaw and demonstrate the improvement. Use for a focused craftsmanship pass across products, services, tools and communication."
user-invocable: true
argument-hint: "[artifact or experience] [quality goal]"
command: /craft
allowed-tools:
  - Read
  - Grep
  - Glob
  - Bash
  - Edit
  - Write
routing:
  triggers:
    - craftsmanship pass
    - refine the finished experience
    - polish the end to end experience
    - compare and refine the result
  pairs_with:
    - testing
    - review
  complexity: Medium
  category: process
---

# Craft

Use this method inside normal delivery. An explicit invocation asks for a focused pass.
Reuse existing acceptance checks and evidence. Follow the active domain skill, scope
and permissions. For advice or review, inspect and recommend within that role.
For a minor edit, check the changed behavior and finish.

## Choose a meaningful comparison

1. Identify who uses the result, what they need to accomplish and what must
   remain reliable. Choose one observable success condition and a likely failure.
2. Experience the current path at the point of use, including entry and aftermath.
   For new work, use the brief and a representative scenario as the baseline.
3. Rank friction by consequence, frequency and reversibility. Trace the first
   place a problem appears. Consider a simpler alternative, including removing
   unnecessary work. Compare alternatives under the same conditions when uncertain.
4. Within implementation scope, refine the highest-impact weakness at its source.
   Revisit the same scenario and an adjacent case. Check accessibility, correctness
   and performance where relevant. Retain the better result and correct regressions.
5. When a problem recurs, improve the shared source or add a focused regression
   case. Continue while another pass can materially improve the requested outcome.
   Stop at the agreed scope. State exactly what you observed and what remains untested.

## Select evidence that fits

| Deliverable | Experience to check | Evidence |
|---|---|---|
| Interface | Enter, complete, correct a mistake and resume on a constrained device | Actual interaction, keyboard focus, clear next action and recovery |
| API or CLI | First use, invalid input, safe retry and downstream consumption | Real invocation, response, exit status and persisted state |
| Service or data pipeline | Partial failure, replay and recovery | Reconciled output, duplicate check and operator-visible signal |
| Writing or analysis | Read in the recipient's context and try to act | Find the decision, check its evidence and identify the next step |
| Creative work | Experience the complete piece at intended speed and scale | Matched comparison of timing, continuity and effect |

For example, after a failed import, verify that the message identifies the bad
row, the operator can correct it and a retry preserves already accepted data.
A green parser test proves only part of that promise.

## Look at visual changes

Any change a user can see needs a look before you report it:

1. Run the real app. If it has accounts, sign in as the test user so you see
   the signed-in screens.
2. Capture each changed screen at a phone width (390 px) and a desktop width
   (1440 px).
3. Open the screenshots and check them yourself. A passing test does not show
   layout, overlap, or contrast problems.
4. Keep screenshots out of the repo; save them with the project's QA output.

## Reach every surface

A change to a shared style, component, rule, or system reaches more than the
screen you edited. List every surface it should reach, such as each page,
mode, theme, platform, and runtime. Check each one, and report the list with
what you checked.

## Calibrate the claim

Use these distinctions when assessing readiness. Report the highest level
demonstrated and the limiting evidence when a readiness assessment is useful.
Use concrete observations and reserve ratings for supported comparisons.

| Level | Proof |
|---|---|
| Implemented | The change exists. |
| Functional | The intended behavior passed a meaningful focused check. |
| Integrated | The real surrounding workflow succeeded. |
| Refined | A specific weakness improved in a matched comparison and nearby behavior held. |
| Exceptional | Representative independent evaluation meets an explicit professional benchmark across relevant variations. |

If the real environment is unavailable, run the strongest safe substitute and
identify the remaining uncertainty. Keep unsupported claims out of the handoff.
