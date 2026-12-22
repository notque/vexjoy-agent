# Context boundary

Choose context changes yourself; do not make the user manage sessions.

| State | Action |
|---|---|
| The live conversation is the main evidence, or decisions are open | Stay in this context |
| Files fully describe the next task | A fresh worker can take it, when parallel work, separate expertise, or context limits justify one |
| Work must survive a pause the user can see | `pl-pause.md` |
| Moving state to another worker or session mid-work | `process` skill, Handoff mode, plus the Task Spec |
| Context is nearly full but the task is coupled | Compact to the evidence the next decision needs |

Use the Task Spec format built by `scripts/build-dispatch.py`; do not invent a
second one. A receiver has none of this conversation: link the evidence and
quote what the next decision needs. A move between contexts does not by itself
make an earlier check stale.
