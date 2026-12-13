# Decisions Loop Mechanics and Answer Reading

Reference for using decisions (Gemini Decisions first, Jev second) as a fallible map during development — not the north star. Expect roughly 90% accuracy when questions have clear, observable answers over minimal state; tests, measurements, code, and user judgment own the final call.

## Run the loop

1. **Fix the destination.** Write a Score ladder: 3-5 levels, each with a `summary` and observable `signals` (counts, sizes, latencies, what a user sees), instead of adjectives. Score the current state as the baseline.
2. **Find the structural cause first.** Ask a focused Choice over approaches before tuning parameters.
3. **Send minimal output evidence, not raw code dumps.** Put only the measured observations each question needs in state: text as shown, p95 from a timed run. Dumping large context with many questions degrades both question quality and accuracy. For a visual goal, send the rendered output as an image with the measured pixels beside it; describing pixels in text is the fallback (`skills/meta/decisions/references/images.md`). A state of settings or intent gets intent judged.
4. **Add a reference:** a known-good example or the last kept version, described like the candidate. For a visual goal, send it as an image too. Without one, the provider scores against its memory.
5. **Pair each judgment with a measured number.** If they disagree, stop and find out why. Drop a metric that agrees only by chance.
6. **Judge before/after** on one state, with the keep bar set first. For visual comparisons, measure the identical-image noise floor and apply the four-way keep rule in `references/hill-climbing.md` ("Keep rule") instead of a fixed `worse < 0.4` cutoff; for text/structured loops, set the bar against a measured baseline and keep every measured guard intact. Keep or revert, and log both.
7. **Ask one clear-answer judgment per question.** Split by trait and group, and add a separate "anything worse or blocking?" Noul. A combined score hides one group's regression.
8. **Let the user recalibrate.** Write the user's observation into the ladder as a signal, re-score the baseline, and continue. Treat user observations as authoritative over prior scores.
9. **Stop** at the target level, or after two rounds with no kept step, and report the blocker.

## Read answers honestly

- A Noul in 0.4-0.6, or a split Choice or Score, is unsettled. Report the split, then split the question, sharpen criteria, or trim/add evidence. If it stays split after one sharpening, escalate the decision to a stronger model instead of looping (`decisions`, Escalate when Jev is unsure).
- Re-ask only after the state or the question set changes, and record the change.
- Treat decisions as one signal alongside deterministic checks (tests, builds, diffs) and user judgment — never as an oracle or solo deploy gate. Before a deploy, merge, migration, or deletion, pair deterministic verification with explicit user approval; if a `ready`, `gap`, or `worse` check is unsettled, verify in code or escalate rather than guessing.
- `confidence` measures distribution shape (or on Gemini, top-answer probability), not correctness. Treat user approval as separate from any decisions answer.

## Mechanics

Call `evaluate_packed(state, questions, timeout=90)` in `scripts/jev_transport.py` (or `decisions.evaluate_packed` in `scripts/decisions.py`), which asks Gemini Decisions first and falls back to Jev in `auto` mode. Read `_meta.provider` and report who answered. Keep state minimal and focused; on Jev through Gateway, keep requests near 3.5k tokens and runs under 50k. `questions` is a dict. Choice uses `criteria` (`what`, `not_for`, `examples`; field names inside are conventions, up to 255 options); Score uses a `criteria` list of `{summary, signals}` (2-10 levels); Noul uses `criteria.true`/`criteria.false`. On Jev, the client pins `jev-1.14.0` (Gateway: `typesafe-ai/jev-1.14.0`) so thresholds stay stable instead of tracking the moving `jev-latest` alias. Send scrubbed text only.

## Report the climb

Per round, report the ladder level before and after with probabilities and provider (`_meta.provider`), measured numbers, what was kept and reverted, and open gaps suggested by the map.
