# Clean Copy

Cut redundant, defensive, or unnecessary user-facing interface copy before editing tone.

## Core Principle

Most bad UI copy does not belong on the screen. Editing for tone makes the wrong string read better instead of removing it. Ask **should this exist** first, and **how should this be phrased** second.

Copy that survives the ladder follows `skills/shared-patterns/interaction-feel.md` #7 and #8: show the two things most people need and reveal the rest on request, and label actions and links with the user's words for their goal ("Returns and refunds", not "Solutions"). Rollback notices for optimistic actions (#5) say plainly what didn't happen.

## The Ladder

Walk every user-facing string down the ladder in order. Stop at the first rung that fires and remove the string.

1. **Does this need to surface at all?**
   If the user would never have wondered unprompted, surfacing an answer plants a worry instead of resolving one.
   - Example: An avatar cropper caption saying *"The preview is rendered at the exact size used on your profile"* introduces doubt about preview accuracy where none existed. Cut it.

2. **Does the label need to exist?**
   A caption or helper label earns its place only when the adjacent control or value is meaningless without it.
   - Cut: *"How many times we retry"* under a field already labeled **Retry limit**.
   - Keep: *"seconds"* beside a bare numeric value **30**.

3. **Is it pre-empting something the user would never have had to consider?**
   Cut copy that rules out a failure rather than describing behavior:
   - **Bug scar tissue**: A caption under **Cancel upload** reassuring the user that already-transferred files are kept instead of wiping the folder like an old bug. *The fix for a fixed bug is the fix. Not a caption about the fix.*
   - **Design-decision defense**: Explanations justifying why a control works the way it does.
   - **Hedging about normal behavior**: Reassurances like *"This may look slow, but it is not"* or *"Don't worry if the count seems off for a moment."*

4. **Rewrite to remove the offending part; if nothing is left, delete the element.**
   Strip the entire `hint` prop, helper string, or explanatory `<p>` element outright instead of shortening it into a stub.

## What Survives

Keep copy only when the user genuinely cannot act without it:

- **Real consequence at the moment of choosing**: Under a destructive action, keep *"Anything not yet synced is lost."* Cut permission slips like *"Only use this when a sync is stuck."*
- **Non-obvious compatibility or scope facts**: *"Works with keys issued after March; older keys need rotating first."*
- **Empty state meaning and next action**: *"No projects yet. Create one and it will appear here."*
- **Units, scale, or format on a bare value**: *"seconds"*, *"MB"*, *"YYYY-MM-DD"*.

## Working Style

- **Read in context**: Inspect every string beside the surrounding label, value, and button on screen; redundancy is invisible in isolation.
- **Cut whole clauses**: Remove full clauses and sentences rather than trimming individual words.
- **Move rare-state copy to that state**: When a string is load-bearing only in a rare error or edge state, render it in that state instead of permanently on the page.
- **Batch review format**: Report findings as `file:line`, the current string, either the rewrite or `cut`, and a brief note naming the failed rung. Leave passing copy untouched.

```markdown
- `src/components/SyncReset.tsx:42` — `"Only use this when a sync is stuck. Anything not yet synced is lost."` -> `"Anything not yet synced is lost."` (rung 3: cut permission slip; kept consequence)
- `src/components/RetryField.tsx:18` — `"How many times we retry"` -> `cut` (rung 2: repeats field label)
```
