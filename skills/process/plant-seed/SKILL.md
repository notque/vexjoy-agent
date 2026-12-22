---
name: plant-seed
description: "Capture forward-looking idea as a seed for future feature design."
user-invocable: false
argument-hint: "<idea description>"
command: /plant-seed
allowed-tools:
  - Read
  - Write
  - Bash
  - Grep
  - Glob
  - Edit
routing:
  triggers:
    - plant seed
    - save idea for later
    - defer this idea
    - remember this for when
    - seed this
    - plant-seed
  pairs_with:
    - workflow
  complexity: Simple
  category: process
  not_for: "designing or building a feature now (use workflow)"
---

# Plant seed

Save an idea for later with the condition that should bring it back. The
`workflow` skill reads `.seeds/index.json` at the start of feature design
([fl-design.md](../workflow/references/fl-design.md)) and shows seeds whose
trigger matches the feature.

If the work should happen now, do it or make a task. Do not plant a seed.

## Plant

1. Get four fields; ask for any that are missing.
   - **action**: what to do.
   - **trigger**: a condition someone can observe, such as "when the API passes
     10 endpoints". Reject "someday": nothing can match it.
   - **scope**: Small (under 1 hour), Medium (1-4 hours), or Large (over 4 hours).
   - **rationale**: the insight behind it, so it still makes sense in months.
2. Make the ID: `seed-YYYY-MM-DD-slug`, with a 3-5 word slug. Append `-2`, `-3`
   when the ID is taken.
3. Search the code for up to 10 related files as breadcrumbs. None is fine.
4. Show the seed and ask: plant it? (yes, no, edit). Write only after yes.
5. Run `mkdir -p .seeds/archived` and append to `.seeds/index.json`. `.seeds/`
   is personal: confirm it is gitignored. If the file is malformed, copy it to
   `index.json.bak`, start with an empty list, and tell the user.

```json
{
  "seeds": [
    {
      "id": "seed-YYYY-MM-DD-slug",
      "status": "dormant",
      "planted": "YYYY-MM-DD",
      "trigger": "observable condition",
      "scope": "Small|Medium|Large",
      "rationale": "why this matters",
      "action": "what to do when triggered",
      "breadcrumbs": ["path/to/file1.go"]
    }
  ]
}
```

## Manage

"List seeds" shows each dormant seed's ID, scope, trigger, and planted date.

| Action | Change |
|---|---|
| Activate | Set `status` to `active`; the trigger is met and work has not started |
| Harvest | The work shipped. Set `harvested` and archive |
| Dismiss | No longer relevant. Set `dismissed` and archive |

To archive, remove the seed from `index.json` and write it to
`.seeds/archived/{seed-id}.json`.
