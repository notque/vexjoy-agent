# Agent and skill evaluation

`scripts/score-component.py` gives a 90-point structural score. It does not judge whether a component is useful. It rewards headings such as `Instructions`, `Phase`, and `**Gate**`, so a short, sound skill can score a D. Do not pad a file to raise the score. Report your own findings separately, and never add points to the score.

1. **Score.**

   ```bash
   python3 scripts/score-component.py skills/<category>/<skill>/SKILL.md --json
   ```

   Read `results[0].checks[*].{name,status,earned,max,detail}` and `results[0].{total,max_total,grade}`. Checks, points, and grade boundaries: `references/agent-evaluation/scoring-rubric.md`.

2. **Read the whole component** and its references. Look for stale or wrong claims, commands that do not run, text a current model does not need, and missing steps for the task it advertises. Length earns nothing.

3. **Run what it names.** `python3 -m py_compile` each script, run `--help`, and grep for `[TODO]`, `[TBD]`, `[PLACEHOLDER]`, and `[INSERT]`.

4. **Check references** with `validate-references.py --check-skill-paths` and `--check-placeholders`.

5. **Report** the score table, then findings by severity, each with file, line, and fix. For a batch, show each item beside the collection average.

   | Severity | Means |
   |---|---|
   | HIGH | broken: syntax error, invalid frontmatter, missing critical reference |
   | MEDIUM | misleading or incomplete guidance |
   | LOW | cosmetic |

Evaluation is read-only. Make fixes as a separate step.
