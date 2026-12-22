# Pipeline Architecture Rules

`pipeline-scaffolder` enforces these on every generated component. Domain expertise goes in a skill reference, and dispatched work runs on a fresh `general-purpose` worker told which reference to load. Agent rules apply only to a private overlay agent the user asked for.

**Rule 1: Single purpose.** Hooks detect and inject. References hold expertise. Skills define phases. Scripts do deterministic work with no LLM calls.

**Rule 2: Size.** A reference passes `python3 scripts/validate-references.py --check-size`; move depth into a subdirectory loaded on demand. An overlay agent stays under 10,000 words with 3-5 hardcoded behaviors.

**Rule 3: Hooks.** Use `hooks/lib/hook_utils.py` (`empty_output()`, `context_output()`). Exit 0 on every path. Stay under 50 ms. Support `CLAUDE_HOOKS_DEBUG`. Make no network calls.

**Rule 4: Phase gates.** Every phase has inputs, outputs, and a checkable gate. No phase starts before the previous gate passes.

**Rule 5: Fan-out.** Fan out only independent work, one worker per creator type, at most 10 at once. Every worker gets the discovery report and the full Component Manifest. Wait for all of them before you integrate.

**Rule 6: Routing.** Every skill has `routing:` frontmatter (`triggers`, `pairs_with`, `complexity`, `category`). Regenerate the index with `scripts/generate-skill-index.py`; never edit it by hand.

**Rule 7: No dead code.** Another component references each component, and `/do` can reach each skill.

**Rule 8: Names.**

| Component | Pattern |
|---|---|
| Domain reference | `{domain}-domain-knowledge.md` or `{domain}-{function}.md` |
| Skill | `{domain}-{function}` |
| Hook | `{pipeline-name}-detector.py` |
| Command | `{action}-{noun}.md` |
| Overlay agent | `{domain}-{function}-engineer` |

**Rule 9: Reuse.** Extend an existing component that covers 70% or more of the need. Record the decision.

**Rule 10: ADR.** The generator writes `adr/pipeline-{name}.md` before discovery. Every generated pipeline also has a Phase 0 that writes `adr/{pipeline-name}-{task-id}.md` (context, decision, constraints, test plan) and reads it again before each main decision.

**Rule 11: No excuses.** "Simple" does not excuse a missing gate, ADR, or routing entry.

**Rule 12: Parallel research.** A research phase dispatches parallel workers: default 4, range 2-6, 5-minute timeout, each with a shared context block and its own output file. Default aspects: code analysis, usage patterns, ecosystem, output examples. In an A/B test (10 trials, 20 outputs) parallel research won all 10:

| Approach | Examples | Completeness |
|---|---|---|
| Sequential | 7.40 | 9.20 |
| Parallel | 8.80 | 9.80 |

Accuracy and structure tied. Exception: research that takes under 30 seconds in total.

**Rule 13: The type matrix covers every canonical chain.** `scripts/artifact-utils.py` once rejected valid operations chains: PROBE after ADR, and MONITOR after PROBE. After you add a chain, run `validate-chain` on every chain in `canonical-chains.md`.

**Rule 14: Fix the generator.** Never fix a generated file by hand. Fix the template, rule, step menu, or chain logic, then regenerate.

**Rule 15: Read sources, not summaries.** A worker that creates a component gets explicit file paths, reads them, and checks every step name, family, and schema against them. Components built from a task summary caused every specification mismatch in the first generator build.

**Rule 16: One authoritative source per concept.** Four files once disagreed on five step families. Update the source first and the derived files in the same change, then run `validate-chain` on all canonical chains.

| Concept | Authoritative source | Derived |
|---|---|---|
| Steps: name, family, output, consumes | `step-menu.md` | `pipeline-spec-format.md` Step Name; `artifact-utils.py` `STEP_FAMILIES` |
| Type compatibility | `step-menu.md` matrix | `pipeline-spec-format.md` Step Family; `artifact-utils.py` `TYPE_COMPAT` |
| Canonical chains | `canonical-chains.md` | `pipeline-spec-format.md` Task Type |
| Artifact schemas | `pipeline-spec-format.md` Output Schema | `artifact-utils.py` `VALID_SCHEMAS` |
| Operator profiles | `pipeline-spec-format.md` Operator Profile | `hooks/operator-context-detector.py` |

**Rule 17: Read list before you create.**

| Creating | Read |
|---|---|
| Any component | The pipeline ADR, this file |
| Skill | `step-menu.md`, `pipeline-spec-format.md`, `canonical-chains.md`, every component it references |
| Domain reference | Every skill that loads it |
| Validator script | Every document whose types it checks |

**Rule 18: ADR hash.** A Pipeline Spec has `adr_path` and `adr_hash`. The scaffolder verifies them and stops on a mismatch:

```bash
python3 ~/.claude/scripts/adr-query.py verify --adr {spec.adr_path} --hash {spec.adr_hash}
```

After creating a component, check it against the sources:

```bash
python3 ~/.claude/scripts/adr-compliance.py check --file {file} \
  --step-menu skills/process/workflow/references/pipeline-scaffolder/references/step-menu.md \
  --spec-format skills/process/workflow/references/pipeline-scaffolder/references/pipeline-spec-format.md
```
