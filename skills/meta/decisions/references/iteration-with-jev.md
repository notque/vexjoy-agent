# Iterating on artifacts with decisions

Improve a skill, rubric, prompt, policy, or other artifact with repeated decision calls. The surrounding program owns candidates,
comparison, selection, and stopping. See `hill-climbing.md` for the loop.

## Before the first round

- Write the policy first: what is a constraint, what may trade off, the largest accepted regression, and what result means stop.
- Run the unedited original as the baseline. Repeat the frozen request to measure answer flips; changes inside that noise are not gains.
- When the comparison runs agents over a corpus, first pass the difficulty pilot in `skills/meta/toolkit/references/blind-ab-tests.md`:
  a baseline at the ceiling or floor cannot show a difference.
- Use the same wording, criteria, evidence window, and model for every candidate, and neutral names.

## Run controlled rounds

Change one thing per round. Prefer complete candidates: locally preferred sentences can add up to a repetitive artifact.

Judge before and after in one request, and score the anchor (the reference) in the same rubric and state form as the candidates as a calibration check. Paired scores in one request agreed within 0.18 over two runs; do not trust a gap under about 0.2.

Before each image round, hash-diff the kept and candidate renders (prove the pixels changed), include a byte-identical control pair (its `better` and `worse` reads are the noise floor, 0.11 to 0.17 in one run), and check by looking that the number you optimize is the visual cause Jev named. A measured gain (eye-window luma +4 and +7) that did not register as better (0.19 to 0.32) was a proxy that agreed with Jev by accident.

Freeze the question set across rounds. A Noul's answer on identical images can move with the sibling questions in the same request: 0.33 became 0.49 to 0.55 when only the other wordings changed, while repeating the identical request varied by 0.03 or less. Keep the same questions in the same request across rounds, or ask `worse` in its own request. Prefer a Choice when a decision must be stable across rounds: in one field run Choices stayed order-stable (margins 1.6 to 2.7) while Noul reads drifted.

## Gating a change with a decided trade-off

Some changes carry a cost you decided on before the round from measured facts, such as an additive block that pushes content down. A plain `worse` Noul fires on that displacement and stays at 0.5 to 0.65 even when `better` is 0.92 or more, an A/B Choice reads 1.0 in both orders, and the task Noul is up 0.65 (3 builds). Telling Jev to ignore the trade-off does not work: plain and excluded wordings read the same when asked alone (0.61 and 0.64, 0.52 and 0.52, 0.65 and 0.74). Do not write an exclusion. Gate the change instead, and decide the gate and its thresholds before the round:

1. A measured guard on the displaced content (for example it stays in the first viewport, by bounding box).
2. A task Noul that the displaced content still serves its purpose (0.7 or more).
3. A `worse` Noul that names what to check (overlap, clipped text, lost controls, confusing repeats) instead of what to ignore, asked alone, under 0.4.
4. A DOM diff of features present before and after decides lost features (`question-design.md`).

Validate the gate before you trust it. The unchanged kept page must pass, and at least 2 known-bad variants (displaced content pushed out, a planted overlap) must fail. If not, fix the wording once and re-validate. Pre-register the thresholds in a commit, and report the plain `worse` beside the gated answers. When an exclusion seems needed, use this gate instead.

Fixing one diagnosed regression moves the judge to the next (0.29 to 0.01, then 0.40 to 0.59), so budget a round per diagnosed cause. If a gated `worse` stays at 0.4 to 0.6, stop and diagnose with a what-got-worse Choice instead of rewording (one field case: the diagnostic read `season_pushed` 0.52, `cramped` 0.23).

If `better` sits near 0.6 over several rounds (0.56, 0.65, 0.66) while the existing UI already serves the job, the change is redundant on that viewport; it is not a wording problem. Park it. A mockup that passes can fail once built: it idealises omitted content (`worse` 0.17 and 0.38 on the mockup against 0.69 and 0.75 on the build), so re-judge the real build before you rank ideas by mockup scores. Put a build hash in the state and assert that it matches the rendered build before you spend a round: a silent failed edit once sent stale state text.

Jev agreement validates the rubric, not the real outcome. Before you promote a rule, test it on held-out tasks or human labels.

Report the baseline, per-dimension probabilities, variance, regressions, cost, rejected alternatives, and what would reverse the decision.
