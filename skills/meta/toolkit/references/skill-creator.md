# Skill creator

Create a skill, then measure whether it helps.

| Signal | Load |
|---|---|
| frontmatter fields, naming, file layout | `references/skill-creator/skill-template.md` |
| eval JSON formats, workspace layout | `references/skill-creator/artifact-schemas.md` |
| eval scripts, HTML viewer, description optimization | `references/skill-creator/bundled-components.md` |

Read `docs/PHILOSOPHY.md` before you write a component. Write to `skills/shared-patterns/dense-complete-writing.md`.

## 1. Check for an existing skill

```bash
grep -i "<domain-keyword>" skills/INDEX.json
grep -ril "<domain-keyword>" skills/*/*/SKILL.md skills/*/*/references/
```

One domain is one skill with many reference files. If a skill covers the domain, add a reference file to it. Create a new skill only when none fits, or when the user confirms after seeing the overlap.

## 2. Write it

Use the template. Put a rule in the step where it applies, with a short reason. Keep only what the model cannot already know: scripts, paths, flags, contracts, thresholds, house rules, and measured failures.

- **`user-invocable`** defaults to `false`: `/do` routes to the skill. Set `true` only when users type the name.
- **`force_route: true`** makes the skill visible to `scripts/pre-route.py`. One trigger that survives the semantic guards then routes the request. Use it only when every trigger is unambiguous, such as a tool name. If a trigger could mean something else in ordinary English, leave the flag off, or add guard or companion entries in `pre-route.py`. `scripts/tests/test_pre_route_*.py` hold the contract.
- **Size:** move detail to `references/` once SKILL.md passes 500 lines. `validate-references.py --check-size` enforces the reference limit.
- **Repeated work** goes in `scripts/` as an argparse CLI. Prompts for workers that only this skill uses go in `agents/`.
- **Failure-mode blocks** need a paired "Do instead". When there is no safe alternative, add `<!-- no-pair-required: reason -->`.
- **Paths:** never publish a path from your machine (`/tmp/x`, `/home/<name>`, `/Users/<name>`). Use a placeholder such as `<your-output-dir>/final.png`.
- **Pattern verdicts:** when a skill lists patterns under an H2 named Mental Models, Heuristics, Phrase Fingerprints, or Patterns, each H3 needs a verdict. Use a `**Verdict**: KEEP` line, a `(KEEP)` tag on the H3, or a `(KEEP-verdict)` tag on the H2. `FOOTNOTE` also ships; `DROP` fails. Add one line of evidence. Rubric: `skills/content/writing/references/cv-extraction-validation.md`.

## 3. Validate and register

```bash
python3 scripts/validate-skill-frontmatter.py skills/<category>/<skill>/SKILL.md
python3 scripts/validate-references.py --check-do-framing
python3 scripts/validate-references.py --check-size
python3 scripts/validate-references.py --check-skill-paths
python3 scripts/check-skill-verdicts.py skills/<category>/<skill>/SKILL.md
python3 scripts/audit-skill-content.py --root skills/<category> --severity high
python3 scripts/generate-skill-index.py
```

All must exit 0. The router cannot find a skill that is missing from `skills/INDEX.json`. Diff the index and check that only your entry changed. For prose-heavy references, also run the `joy-check` skill: the pairing script does not catch tone.

## 4. Test it

1. Write two or three realistic prompts with real detail (paths, column names, constraints).
2. Run each prompt twice in parallel: one worker reads the SKILL.md first, one does not. Save both outputs.
3. Run deterministic checks first: build, tests, lint.
4. Compare blind with `skills/meta/toolkit/agents/skill-creator/comparator.md`.
5. Grade assertions with `skills/meta/toolkit/agents/skill-creator/grader.md`. A useful assertion fails without the skill.
6. Aggregate with `aggregate_benchmark.py`, then read the transcripts. Remove instructions that waste turns.
7. Change the skill, rerun everything into `iteration-<N+1>/` with baselines, and stop when pass rates flatten.

A fix that helps only one test case is overfitting. When rounds do not converge, add more varied prompts.

| Failure | Cause and fix |
|---|---|
| Empty output from `run_eval.py` | `--skill-path` must name the directory that holds `SKILL.md`, not the file |
| Every run passes with and without the skill | The assertions test structure. Make them test behavior |
| The skill does not trigger | Add the phrases users say to `routing.triggers`, then run `optimize_description.py` |
