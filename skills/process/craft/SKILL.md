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

A focused pass on one result. Follow the active domain skill, scope and
permissions. For advice or review, recommend and do not edit.

Pick one success condition for the person who uses the result. Run the current
path first, fix the weakness that costs them most, then run the same path again
and one nearby case.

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

Report the highest level you demonstrated, and what limits it.

| Level | Proof |
|---|---|
| Implemented | The change exists. |
| Functional | The intended behavior passed a meaningful focused check. |
| Integrated | The real surrounding workflow succeeded. |
| Refined | A specific weakness improved in a matched comparison and nearby behavior held. |
| Exceptional | Independent evaluation meets an explicit professional benchmark across relevant variations. |

If the real environment is unavailable, run the strongest safe substitute and
name what stays unproven.
