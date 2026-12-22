# Interview and Ambiguity Triage

Phase 3 protocol for unresolved requirements, decisions, and multi-round interviews.

## Unresolved-State Triage

| Unresolved state | Action |
|---|---|
| Low impact, reversible, or covered by a safe convention | State the assumption and execute. |
| One high impact decision owned by the current user | Ask one question with a recommendation, then execute. |
| Two or more high impact decisions owned by the current user | Use `skills/process/workflow/references/pl-depth-first-interview.md`: batch the independent frontier, then traverse genuine dependencies. Apply the bounds below. |
| Facts, constraints, preferences, or approval exist with another person | Draft the question or form for that person and obtain authorization before sending. |
| Evidence can settle the choice faster than discussion | Build the smallest prototype: Question → Evidence → Verdict → Next action. |

## Interview Scope and Continuation

- **Explicit interview requests**: "interview me" or "grill me" opts into exhaustive material coverage until shared understanding or a user stop, with no arbitrary question or round cap.
- **Implicit router-initiated interviews**: earn their interruption cost through likely avoided rework and stay bounded to at most five questions and three decision rounds, plus at most one concise confirmation response.
- **Skip-questions directives**: "Just build it", "skip questions", and equivalents apply recommended defaults and continue immediately.
- **Non-terminal rule**: an interview that suspends an active delivery objective is never terminal. Compile the decisions and automatically resume the originating build, fix, deploy, validation, or other execution flow. Report the decision artifact alone only when the user explicitly asked for an interview artifact or excluded implementation.

## Frontier Batching and Confirmation

1. Ask all questions that do not depend on each other in one round, with a recommendation for each, and wait once.
2. When a structured question UI limits questions per call, split the round at that limit. Keep the pending questions unchanged
   unless an answer invalidates one.
3. After the last round, ask one short confirmation, then resume. Skip it when the user already said to proceed.
