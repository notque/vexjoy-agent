---
description: "Run the complete 34-stage implementation workflow for a large, multi-system, multi-wave, or CPU-delegated 5 Star Booker GM program."
version: 1.0.0
route_to:
  agent: general-purpose
  skill: game-dev
  reference: skills/game/game-dev/references/gm-brilliant-implementation.md
trigger:
  phrases:
    - large GM implementation
    - large GM feature
    - multi-system GM feature
    - multi-wave GM program
    - GM systems overhaul
    - CPU systems harmony
    - Auto Book multi-system improvement
parameters:
  - name: task
    required: true
    description: "The large GM implementation outcome."
---

# gm-brilliant-implementation

Invoke through `/do`:

```text
/do run gm-brilliant-implementation for a multi-system GM feature
```

The route uses a `general-purpose` worker with the `workflow` skill's `project-coordinator` reference to execute the
`game-dev` reference `gm-brilliant-implementation.md`. It presents seven canonical
operator phases while executing 34 validated runtime stages.

Small isolated fixes do not use this command. Route them through `quick`, the
target project-context skill, or the focused test/review skill.
