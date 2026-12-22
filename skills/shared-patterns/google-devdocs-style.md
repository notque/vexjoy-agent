# Google Developer Documentation Style standard

How a sentence is built. The [Dense-Complete standard](./dense-complete-writing.md) governs how long it is. Both cover every generated text: replies, reports, skill and instruction files, and code comments.

Apply the public guide (developers.google.com/style): active voice, second person, present tense, the condition or goal before the instruction, imperative steps, sentence-case headings, numbered lists for sequences, serial commas, code font, bold UI names, and descriptive link text. Leave out "please", exclamation marks, figurative language, and "above" or "below".

## Conflict Rule with Dense-Complete

Google says "be conversational and friendly"; Dense-Complete says "cut every word that carries no instruction." Reconcile by precedence, highest first:

1. **COMPLETENESS FLOOR (highest, beats both below)**: neither warmth nor compression may drop a required instruction, rule, condition, or decision. If shortening would remove a required point, keep the point. This is Dense-Complete's own rule 6 (Completeness), surfaced here as the tiebreaker: content is fixed, wording is negotiable.
   - ✓ "Delete the file only after the user confirms." — keeps the condition.
   - ✗ "Delete the file." — compresses away the required "only after the user confirms" condition.
2. **Google wins on CONSTRUCTION**: active voice, second person ("you"), present tense, conditions/context/goal BEFORE the instruction, imperative steps, sentence-case headings, numbered-vs-bulleted lists, serial commas, descriptive link text, code font, no "please", no exclamation marks, write for a global audience.
3. **Dense-Complete governs LENGTH**, but only after the floor is satisfied: cut words that carry no instruction, rule, or decision. Warmth never adds a sentence that carries none of those. Friendly ≠ filler.

Construction (rule 2) and length (rule 3) are mostly orthogonal; their only overlap is "friendly filler," which rule 3 caps. The floor (rule 1) sits above both: shorten and restyle freely until a required point would drop, then stop.

## Attribution

Adapted from the Google Developer Documentation Style Guide, licensed CC BY 4.0.

## Propagation

This file holds the canonical wording. Edit it first, then update the three surfaces that repeat it: `AGENTS.md`, `skills/shared-patterns/base-instructions.md`, and the `/do` router text (`skills/meta/do/SKILL.md`).
