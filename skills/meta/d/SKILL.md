---
name: d
version: "3.1.0"
description: "Router that runs the work in the main loop: picks skill, pipeline, and stack with /do's rules; Jev checks intent and attaches skills. Don't invoke inside an active worker subagent."
user-invocable: true
argument-hint: "[request]"
allowed-tools:
  - Read
  - Bash
  - Grep
  - Glob
  - Skill
  - Agent
routing:
  triggers:
    - "jev router"
    - "route with jev"
    - "use the d router"
  not_for: "Requests that name another router or skill directly; /d routes the request, then runs it in the main loop."
  category: meta-tooling
---

# /d — Decisions intent check, then graph loop

`/d` does two things: (1) a **decisions check of intent** (via `jev-route.py` + `jev-intent-align.py`, clarifying only when ambiguous), then (2) hands straight into `/do`'s **graph loop** (`scripts/graph-loop.py`, `skills/meta/do/references/graph-loop-default.md`). It shares `/do`'s exact manifest (`get-routing-manifest.sh`), rule text (`print-route-rules.py`), `build-dispatch.py`, and `d-preflight.py`. `pre-route.py` keeps git/PR and security work on their quality gates; Jev checks intent alignment and attachment signals; scripts validate the pick and enforce gates.

Print `/d > Phase N: NAME` at each phase. Design: `references/jev-classifier-design.md`. `$SDIR`: `${HOME}/.claude/scripts`, else `.gemini`/`.hermes`/`.factory`/`.codex`/`.reasonix`, else repo `scripts/`.

---

### Phase 1: CLASSIFY

**Step 1 — JEV_RESULT.** When `JEV_RESULT` is in context (the
`jev-route-injector` hook ran), use it. Otherwise:

```bash
REQUEST_FILE=$(mktemp); printf '%s' "{user_request}" > "$REQUEST_FILE"
python3 "$SDIR/jev-route.py" --request-file "$REQUEST_FILE" --json-compact
```

Keep `REQUEST_FILE` until Phase 5. On Antigravity (`agy`), avoid `$(...)` and `>` shell redirections before the Phase 3 banner: pass `--request` directly or write temp files with `write_file` (`skills/meta/do/references/antigravity-execution.md`). Fields you use: `forced` (the safety force
route: `pr-workflow`, `pr-pipeline`, `security`, or `null`), `stack`,
`project` (repo languages, frameworks, datastores, or `null`), `signals`,
`domain_scores`, `error`. Jev failure never blocks routing.

**Step 2 — Pick.** Set complexity per `/do` Phase 1 (Trivial, Simple, Medium,
Complex). Trivial: go to Phase 1T. Otherwise load the rules and the manifest
and apply every rule:

```bash
python3 "$SDIR/print-route-rules.py"
bash "$SDIR/get-routing-manifest.sh" --request-file "$REQUEST_FILE"
```

If Bash truncates the manifest or saves it to a file, read all of it. Use
`JEV_RESULT.project` when the request names no language. Hold the decision as
JSON, unprinted:

```
{"skill": "<SKILLS: name or null>", "pipeline": "<PIPELINES: name or null>",
 "stack": ["<domain SKILLS that ride with skill, e.g. programming for Go>"],
 "workers": [{"skill": "<SKILLS: name>", "scope": "<files or part this worker owns>"}],
 "complexity": "simple|medium|complex", "confidence": "high|medium|low",
 "reasoning": "<one sentence>"}
```

When `JEV_RESULT.error` is set, add `"signals": {...}` with your own true/false
for `tests_requested`, `research_needed`, `comprehensive_review`,
`local_only`, `objective_loop_worthy`, `deeper_worthy`, `strict_scope`,
`review_only`, `spike_requested`, and `ship_requested` (`/do`'s Phase 3
signals); finalize attaches skills and `prompt_presets` from them instead of Jev's.

`stack` names the domain skill when `skill` is a methodology (e.g. `programming` for Go); `workers` holds independent fan-out parts (`[]` for one thread); add `"agent": "<AGENTS: name>"` only for a matching private overlay agent (keeping `skill`). When `JEV_RESULT.forced` is set, its `skill` and `pipeline` win in Step 3 while your `stack` and `workers` stand.

**Step 3 — Finalize.**

```bash
python3 "$SDIR/jev-route.py" --finalize --result-file "$RESULT_FILE" --decision-file "$DECISION_FILE" --json-compact
```

Hold the output as `ROUTE` (`agent`, `skill`, `pipeline`, `workers`, `attach`,
`prompt_presets`, `complexity`, `confidence`, `reasoning`, `source`, `problems`).
The script checks names against the live manifest, applies the safety force
route, fills an empty skill with `workflow`, builds `attach`, and resolves
`prompt_presets` (combining explicit flags with preset Noul signals while
gating auto-inferred `deeper` off Trivial/Simple chores). `problems` set: fix the
decision and finalize once more; carry what remains into `task_spec.gaps`. An
`error` key with no route fields: use your decision with `attach` `[]`.

**Step 4 — Preflight.** Simple and above, once you know the paths you will
create or change:

```bash
python3 "$SDIR/d-preflight.py" --paths <planned paths>
```

It names each safety gate those paths will hit and its cost (an ADR and its
3-reviewer consultation, a commit blocked on a key-shaped string or a private
name). Advisory, exit 0. Act on it now: pick the cheaper path or plan the
cost into the work, instead of meeting the gate mid-commit.

---

### Phase 1T: TRIVIAL

Run Phase 2 with `{"complexity": "trivial"}` as the route file, then
`build-dispatch.py` with `"execution": "main", "skill": "-", "complexity":
"trivial"` (Phase 5 shape). Show `Classification: Trivial`, then answer or do
the one-line action. Skip Phases 3-4.

---

### Phase 2: ALIGN INTENT (every route)

Write `PROPOSED_INTENT`: one or two sentences stating the outcome and each
deliverable the request names or directly requires. Copy every explicit
constraint in the user's words: limits ("only", "at most"), exclusions
("don't touch", "do not deploy"), required methods, and authorization
boundaries. Add no deliverable the user did not ask for (extra tests, docs,
cleanup, refactors, verification). Add no notes about missing inputs; the
validator decides on clarification. Do not describe the skill or mechanics as
the outcome.

Put `ROUTE` and the intent in files, then:

```bash
python3 "$SDIR/jev-intent-align.py" --request-file "$REQUEST_FILE" --route-file "$ROUTE_FILE" \
  --proposed-intent-file "$INTENT_FILE" --json-compact
```

It returns `alignment` (`aligned`, `review`, `unavailable`, `error`),
`clarification_needed`, and `issues`, and writes a receipt for this request
and intent. Show:

```
Intent alignment (/d):
  -> Restated outcome: [PROPOSED_INTENT]
  -> Jev: [alignment] [issues, if any]
```

| Result | Do |
|---|---|
| `clarification_needed` | Ask one concise question naming the ambiguity (or emit the 5-line card from `skills/meta/do/references/prompt-compiler.md` on `--shape` or underspecified prompts). Stop until answered. |
| `review` | Correct the intent or the route and run the validator once more. Carry remaining issues into `task_spec.gaps`. |
| `unavailable` / `error` | Say validation was unavailable and continue. A Jev outage never becomes a rejection. |
| `aligned` | Continue. |

`build-dispatch.py` with `"router": "d"` enforces this table: it refuses to run without
a receipt for the exact `request_verbatim` and `intent`, on a clarification
without `task_spec.clarification`, and on `review` with empty `gaps`. It is a
tool check, not a hook; skipping the script skips the gate.

---

### Phase 3: DECIDE

Use `ROUTE` as validated. `complexity` `null` → `medium` (a one-line fix →
`simple`). Print together:

```
===================================================================
 ROUTING (/d): [brief summary]
===================================================================
 Intent (/d):
   -> Restated: [PROPOSED_INTENT]
   -> Alignment: [alignment] [— issues, if any]
 Selected:
   -> Execution: main loop | dispatch ([reason]) per part
   -> Skill: [ROUTE.skill] - [ROUTE.reasoning]
   -> Attached: [ROUTE.attach, or "none"]
   -> Pipeline: [ROUTE.pipeline, if set]
   -> Source: [ROUTE.source] (confidence: [ROUTE.confidence])
===================================================================
```

---

### Phase 4: ENHANCE

`stack` = `ROUTE.attach` in order, plus `anti-rationalization-core` and
`decisions` (always on, every route; `build-dispatch.py` adds `decisions` and
its short block when missing). Copy the
names exactly; `build-dispatch.py` rejects names absent from
`skills/INDEX.json`.

| Source | Attaches |
|---|---|
| `JEV_RESULT.stack` (pre-route, e.g. a `.go` file with PR or security work) | its entries, first |
| Domain floor: your decision's `stack` | e.g. `programming` for Go, Kotlin, PHP, and Swift work; `kubernetes`; `frontend` |
| A game runtime, geometry, motion, or asset step matches the GAME RUNTIME RULE or GAME GEOMETRY RULE printed in Phase 1 | Attach `game-dev` and load the reference the rule names. Keep the owning project route, its rigs and validation gates, and the approval gate for major rewrites. |
| `domain_scores` at 0.6 or higher | `programming`, `frontend`, `kubernetes`, `testing`, `decisions`, `research` |
| `tests_requested` / `comprehensive_review` / `objective_loop_worthy` | `testing` / `review` / `workflow` |
| Request says "our rules", "our standards", "up to standard", "polish it", or "improve X" with no skill named | Load `skills/meta/do/references/standards-resolution.md`: classify the target, attach its domain skill and standards, run audit → fix → verify |
| `local_only` | `local-only` shared pattern and `--local-only` preset |
| `strict_scope` / `review_only` / `spike_requested` / `ship_requested` (at 0.6+) | `--strict-scope` / `--review-only` / `--spike` / `--ship` in `ROUTE.prompt_presets` |
| Explicit `--deeper` or `deeper_worthy` at 0.6+ (Medium/Complex only) | `--deeper` in `ROUTE.prompt_presets`; load `skills/meta/toolkit/references/prompt-engineering.md` (Ambition axes), run the 4-question Depth pass inline, and proceed directly (pause only on `/prompt` or `--shape`). Auto `--deeper` skips Trivial/Simple chores; explicit `--deeper` always applies. |

At most three beyond `skill`. Two calls stay with you: `comprehensive_review`
attached `review` and a real multi-file diff exists → `right-size-review.py`
outranks it, drop `review`; `signals.research_needed` → add a `research` part
to `workers`.

---

### Phase 5: EXECUTE (main loop by default, bounded graph-loop model)

For Simple+ work, run inside the bounded execute-verify-fix loop (`execute -> verify`, looping on `fail`, escalating to a `toolkit` builder node on capability `gap`). In graph/fan-out runs, skills attach only to worker nodes and command `verify` gates carry no skills; single-node Simple runs stay in-thread. Multi-step or resumable work uses `scripts/graph-loop.py` (`skills/meta/do/references/graph-loop-default.md`). Write the decision to a file and run, with `request_verbatim` unchanged and
`intent` exactly `PROPOSED_INTENT`:

```bash
python3 "$SDIR/build-dispatch.py" --json-file "$DISPATCH_FILE"
```

```
{"router": "d", "execution": "main", "provider": "<anthropic|openai|google|antigravity|other>",
 "skill": "<ROUTE.skill>", "pipeline": "<ROUTE.pipeline; omit when null>",
 "complexity": "<ROUTE.complexity>", "stack": ["<ROUTE.attach, in order>", "anti-rationalization-core", "decisions"],
 "prompt_presets": ["<ROUTE.prompt_presets; omit when empty>"],
 "verify_cmd": "<command whose exit 0 proves the work; omit if none>",
 "write_scope": ["<paths or globs the work may change; omit if open>"], "test_edits": ["<existing tests the task must change; omit if none>"],
 "task_spec": {"request_verbatim": "<user message, unchanged>", "intent": "<PROPOSED_INTENT>",
               "constraints": "<rules, limits, authorization>", "gaps": "<open alignment issues>",
               "acceptance": "<command> -> <expected>", "files": "<planned paths>",
               "scenario": "<real-scenario check, when files touch installer/hooks/routing>"}}
```

Set `"provider": "google"` on Antigravity/Gemini so `build-dispatch.py` emits `~/.gemini/config/skills/<name>/SKILL.md` read directives instead of `Skill` tool calls. Medium and Complex main routes also need `task_spec.acceptance` (the check
that proves the work), and `task_spec.scenario` when `files` touch the
installer, hooks, or routing scripts: a real-scenario run, not only unit tests.
The script refuses without them and prints the closing verifier step.

It prints the marker (`router=d`, recorded for telemetry), any active prompt presets (`--strict-scope`, `--spike`, `--review-only`, `--ship`, `--local-only`, `--deeper` auto-extracted from `request_verbatim` or passed via `"prompt_presets"`), the skill-load
directives, the pipeline's phases, the reference-loading rule, and the local-only
block when `local-only` is in the stack. Load the printed skills (on Claude Code, call the `Skill` tool as printed; on Antigravity, read `~/.gemini/config/skills/<name>/SKILL.md`), read
the matching references, and do the work in this thread, running every
pipeline phase in order.

**Dispatch only when it pays**, one `build-dispatch.py` call per worker with
`"execution": "dispatch"`, a `model` from Model choice, and one
`dispatch_reason`:

| `dispatch_reason` | When | The script requires |
|---|---|---|
| `fan-out` | independent parts that each need a fresh context (`ROUTE.workers`, a pipeline's parallel phase) | `task_spec.ownership` or `files` |
| `worktree` | work that needs worktree isolation | `flags.worktree: true` |
| `haiku-gather` | read-only gathering (locate, cite, excerpt, fetch) that this thread judges | `model: "haiku"` (Claude) or low-risk gather model (`gemini-4-neon-low`, `flash`, `flash_lite`, `gemini-4-hydrogen*`, `gemini-3.8-flash*`) on `provider="google"`/`"antigravity"` |
| `verifier` | an independent reviewer or verifier of work already done | `task_spec.acceptance` |
| `overlay-agent` | `ROUTE.agent` is a private overlay agent (not `general-purpose`) | `"agent": "<ROUTE.agent>"`, a live overlay agent |
| `context-budget` | one long job whose reading would flood this thread and is not needed afterwards | `task_spec.files` names 10+ existing files or 50+ KB (measured); `acceptance` says what comes back |

A dispatch also needs `references`: one or more files from the skill's
`references/` directory, so the worker gets the skill and
the reference (optional for `overlay-agent`: the agent file carries its domain). The script lists the options when they are missing. On Claude Code, emit parallel `Agent` calls in one message. On Antigravity (`agy`), dispatch via `invoke_subagent` (`Workspace="branch"|"share"` for concurrent edits, `"inherit"` for read-only/sequential) or `run_workflow` for staged pipelines; call `swarm` only when `/swarm` is active. PR work in a worker: `constraints` says
commit locally, report the SHA, and never push or open a PR without the
go-ahead. Creation, plan-file, quality-loop, and auto-pipeline rules follow
`/do` Phase 4.

#### Model choice

Set each dispatch's `model` from the task-type table in `skills/meta/do/references/model-selection.md` (Model choice), the canonical copy with tiers, overrides, and the escalation order. Pass the same `model` on every Claude `Agent` call, including Explore and Plan.

On Antigravity (`agy`) / Google AI, check `detect-workflow-capability.py`, load `skills/meta/do/references/antigravity-execution.md`, set `provider="google"`, and discover live IDs via `discover-agy-models.py` (`agy models`). Respect the 3-surface model contract: use live session/CLI IDs in `build-dispatch.py` telemetry and pass `--subagent-spec` to map `invoke_subagent.Model` strictly to `inherit|flash_lite|flash|pro`. Main-loop work runs on the session model; the table sets each dispatch's model.

---

### Post-execute: VERIFY (Medium and Complex)

Before you report done, run the closing step build-dispatch printed: one
`verifier` dispatch that gets the change, not your conclusion, and runs
`acceptance` and `scenario`. Verify that new behavior, bug fixes, retries,
fallbacks, and error paths emit observable telemetry (structured logs,
counters, timings, or reason codes; secrets redacted) rather than failing
silently. Fix what it confirms, re-run the failed check, and report its
verdict. Unit tests passing is not the verdict: both blocking bugs in PR #1156
passed 8,038 tests and fell to an install-then-upgrade run.

### Post-execute: GRILL-DECISIONS (optional map check)

When the work produced a plan, spec, or design and you are genuinely unsure
about a risky slice (or the user asked for a grill), run an optional map check
instead of treating grilling as an automatic gate. Target the specific risky
section with a small set of clear-answer questions (`--questions-file`) rather
than dumping a full artifact blindly:

```bash
python3 "$SDIR/grill-decisions.py" --file <risky-slice-or-artifact> --mode plan --questions-file <battery.json>
```

Treat findings as a roughly 90% map signal, not a ship verdict. Exit 1: show
the findings alongside your own check and decide or ask whether to address
them. Exit 0: note "decisions grill: clean". Skip when you are sure, for
code-only output (use `--mode code` only when unsure on a code slice), pure
research answers, and when a grill was the request.

---

## Errors

`jev-route.py` errors resolve to an `error` key; routing continues and Phase 2
reports unavailable. When changing how a script builds or sends Jev requests,
apply `skills/shared-patterns/jev-production-lessons.md`.

## References

- `references/jev-classifier-design.md`: contract, what Jev decides, what code enforces
- `references/model-task-fit.md`: model per task type, re-measure method
- `skills/meta/d/SPEC.md`, `skills/meta/d/EVAL.md`: maintenance contract and evals (load only to change or evaluate /d)
- `skills/meta/do/references/antigravity-execution.md`: Antigravity (`agy`) / Google AI execution, 3-surface model contract, and dispatch tools
- `skills/meta/do/references/prompt-compiler.md`: one-turn 5-line prompt compiler (`--shape` / `/prompt`)
- Scripts: `jev-route.py`, `print-route-rules.py`, `jev-intent-align.py`, `d_gate.py`, `build-dispatch.py`, `prompt_presets.py`, `d-preflight.py`, `router-metrics.py`
- Rule text: `skills/meta/do/SKILL.md` Phase 2, printed by `print-route-rules.py`
