# Clean copy

Most bad interface copy should not be on the screen. Ask **should this exist** before **how should this read**. For copy that survives, use the words people use for their goal, show what most people need first, and never claim a success that is not certain.

## The ladder

Walk every user-facing string down the rungs. Stop at the first that fires, and remove the string.

1. **Does it need to surface at all?** If the user would never have wondered, the answer plants a worry. Cut an avatar cropper caption that says *"The preview is rendered at the exact size used on your profile"*.
2. **Does the label need to exist?** Keep it only when the control or value means nothing without it. Cut *"How many times we retry"* under **Retry limit**. Keep *"seconds"* beside a bare **30**.
3. **Does it rule out a failure instead of describing behavior?** Cut:
   - Bug scar tissue: a caption that reassures users about a bug you already fixed.
   - Design defense: why a control works the way it does.
   - Hedging about normal behavior: *"This may look slow, but it is not"*.
4. **Remove the offending part.** If nothing is left, delete the whole `hint` prop, helper string, or element. Do not shorten it to a stub.

## What survives

- A real consequence at the moment of choosing: *"Anything not yet synced is lost."*
- A non-obvious scope or compatibility fact: *"Works with keys issued after March; older keys need rotating first."*
- What an empty state means, and the next action.
- Units, scale, or format on a bare value.

Judge each string on screen, beside its label, value, and button. Move copy that matters only in a rare state into that state.

## Report format

List only the failures: `file:line`, the current string, the rewrite or `cut`, and the rung.

```markdown
- `src/components/SyncReset.tsx:42` — `"Only use this when a sync is stuck. Anything not yet synced is lost."` -> `"Anything not yet synced is lost."` (rung 3)
- `src/components/RetryField.tsx:18` — `"How many times we retry"` -> `cut` (rung 2)
```
