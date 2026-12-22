---
name: do
description: "Classify user requests and route to the correct skill, pipeline, and stack. Primary entry point for all delegated work. Don't invoke inside an active worker subagent or for pure conversational Q&A."
user-invocable: true
argument-hint: "<request>"
allowed-tools:
  - Read
  - Bash
  - Grep
  - Glob
  - Skill
  - Agent
routing:
  triggers:
    - "route task"
    - "classify request"
    - "which skill"
    - "delegate to skill"
    - "smart router"
  category: meta-tooling
---

# /do - Graph Loop Router

`/do` is a **graph loop**: classify the request, pick skill + pipeline + stack, and execute it inside a bounded `execute -> verify` loop (or a multi-node graph with fan-out barriers and loop-backs) via `scripts/graph-loop.py` (`references/graph-loop-default.md`). When any node hits a missing capability (`gap`), the graph escalates once to a gated `builder` node (`toolkit`) and returns to `verify`. Pure Q&A and single-file Trivial edits stay direct.

`/d` adds a decisions check of intent first, then enters this exact same graph loop (sharing `get-routing-manifest.sh`, `print-route-rules.py`, `build-dispatch.py`, and `d-preflight.py`).

Run Trivial/Simple in-thread across Claude Code and Antigravity unless dispatch pays (fan-out, ~5+ files, worktree, read-only gather, or overlay agent). Medium/Complex dispatch workers (`general-purpose` on Claude Code; `self`/`research` on Antigravity); reading ≤5 files for Task Spec is routing work (more → Explore/research). Deliver tested, documented work in Dense-Complete + Google DevDocs style (`build-dispatch.py` injects both).

## Instructions

### Phase Banners

Emit `/do > Phase N: PHASE_NAME — ...` each phase and the `===` routing banner after Phase 2 (pure Q&A / zero-edit turns may use a 1-line header).

---

### Phase 1: CLASSIFY

Read `AGENTS.md` first.

| Complexity | Worker | Skill | Direct |
|---|---|---|---|
| Trivial | No | No | Main thread; ONLY named file path |
| Simple | When dispatch pays | Yes | Main thread; dispatch only when it pays |
| Medium | `general-purpose` | Required | Route |
| Complex | `general-purpose`; 2+ when parts are independent | 2+ | Route |

Beyond a named file = Simple+ (uncertain → UP; `references/progressive-depth.md`). Never Trivial: repos/URLs, opinions, git, codebase Qs, process, comparisons. Parallel FIRST for 2+ failures or 3+ subtasks (`research`, `workflow`, `process`).

**Creation Detection**: create/scaffold/build/"add new"/"new [component]" targeting skill/pipeline/hook/feature/plugin/workflow/voice at Simple+ → `is_creation=true`, Phase 4 Step 0 (exclude debug/review/fix/refactor/explain/audit).

**Prompt shaping & presets**: `/prompt` or `--shape` pauses with the 5-line ratification card (`references/prompt-compiler.md`). Standalone flags (`--strict-scope`, `--spike`, `--review-only`, `--ship`, `--local-only`, `--deeper`) and Phase 3 auto-detected presets inject via `build-dispatch.py` (`prompt_presets.py`). `--strict-scope` workers claim their paths first (`references/scope-claims.md`). Auto-triggered `--deeper` runs the 4-question Depth pass inline and proceeds directly.

**Gate**: Complexity set. Creation → `[CREATION REQUEST DETECTED]`. Trivial: direct. Simple+: Phase 2.

---

### Phase 2: ROUTE

**Goal**: fill every earned slot (`skill`, `pipeline`, `workers`). Semantic self-route runs FIRST against the manifest; `pre-route.py` runs AFTER as guardrail. Route on INTENT (`references/routing-examples.md`).

**Step 0: Semantic self-route (PRIMARY)**

```bash
SDIR="${HOME}/.claude/scripts"; [ -d "$SDIR" ] || SDIR="${HOME}/.gemini/scripts"; [ -d "$SDIR" ] || SDIR="${HOME}/.hermes/scripts"; [ -d "$SDIR" ] || SDIR="${HOME}/.factory/scripts"; [ -d "$SDIR" ] || SDIR="${HOME}/.codex/scripts"; [ -d "$SDIR" ] || SDIR="${HOME}/.reasonix/scripts"
REQUEST_FILE=$(mktemp); printf '%s' "{user_request}" > "$REQUEST_FILE"
bash "$SDIR/get-routing-manifest.sh" --request-file "$REQUEST_FILE"; rm -f "$REQUEST_FILE"
```

Hold unprinted JSON (`[do-route]` is the external trace):
`{"skill":"<SKILLS:|null>","pipeline":"<PIPELINES:|null>","workers":[{"skill":"<SKILLS:>","scope":"..."}],"reasoning":"...","confidence":"high|medium|low"}` (`workers`: extra fan-out or `[]`; add `"agent":"<AGENTS:>"` only for a matching overlay agent, keeping `skill`).

**Routing rules (ALL apply):**

```
SECTION-INTEGRITY RULE (HARD — never violate):
- `skill` and `workers[].skill` come from SKILLS: or null; `pipeline` from PIPELINES: or null.
- FORCE skills fill `skill` only; FORCE pipelines fill `pipeline` only (run still needs `skill`).
- `agent` comes from AGENTS: or is absent; never name retired specialist agents.

FORCE-ROUTE RULE: FORCE entries match semantically on user intent, never idioms/metaphors (`references/routing-examples.md`). A FORCE pipeline (6 of the 26) binds `pipeline` the same way; `pre-route.py` enforces guards while semantic routing owns intent.

PIPELINE-SELECTION RULE: 26 pipelines are available in PIPELINES:. Pick one when:
(1) intent semantically matches a pipeline, OR
(2) work has 3+ steps, gather-then-synthesize, mixed script+LLM, or durable artifacts, OR
(3) Phase 1 classified Complex.
Return null for single-step single-worker tasks (`references/routing-examples.md`).

FAN-OUT RULE: `workers` holds EXTRA `general-purpose` workers (`skill` + `scope`), `[]` if one suffices. Fan out for independent parallel parts on separate files (2+ failures, 3+ subtasks, per-language review, multi-domain gather); stay single when files overlap or stages depend sequentially. For Complex, look for independent parts first. Approved multi-subagent plans/specs must dispatch every defined subagent individually — never collapse them.

SPECIFICITY RULES:
- Most specific match ("Go tests" → `testing` + stack `programming`).
- Domain skills hold domain rules; methodology skills (`testing`, `review`, `debugging`) set method — put one in `skill`, the other in Phase 3 `stack`.
- Prefer semantic match and task verbs (review, debug, refactor, test) over bare keyword overlap.
- Genuine git/PR operations (push, commit, open/merge PR) select `pr-workflow`; metaphors do not.
- `skill` is one string, never an array.
- "Improve X" / "make X better" with a target means edit via X's domain skill (`references/standards-resolution.md`); `improve` only for audits, ranked plans, or handoff plans.

GAME RUNTIME RULE: For playable game builds or changes to gameplay, scene hot reload, in-game editing, live inspection, touch controls, adaptive quality or multiplayer rooms, select or attach `game-dev` and load `references/live-game.md`. Keep project routes primary. Require a step-by-step plan and explicit approval before major core rewrites. Skip for asset-only jobs and non-game reloads.

GAME GEOMETRY RULE: Select `game-dev` and load its `references/forma.md` for Sculta (formerly Forma) when creating, revising or finishing rigid game props. Infer the route from the deliverable, even without a tool name (“widen the floor grille and add two slots”, “move the GLB lid pivot to its hinge”).
- For game motion ("animate this gate", "rig a folding chair", "simulate a cape"), select `game-dev` and load `references/bonedry.md` (BoneDry). Skip it for static pivots or runtime-only gameplay logic.
- For game asset handoffs (vector profiles, tileable PBR maps, convex hulls, LODs, lit previews, level layout checks, procedural nature, repeated multi-engine builds), load `game-dev` → `references/nebula.md`, which covers Clipen, hypbr, Hullyeah, Jolteon, Caulker, Rootcause and Planner. For 2.5D sprite stacking load `references/sprite-stacking.md`.
- Tool scope per deliverable: `skills/meta/do/references/game-tool-scope.md`, loaded after the route is picked.
- When a project, FORCE or methodology route owns the job, keep it primary and attach `game-dev` for the geometry or motion step. Preserve existing skeletons, retargeting and animation review gates.
- Keep manual UVs, texture baking, sculpting, custom weights and editable Blender rigs in Blender. Honor explicit tool constraints. Skip the geometry route for flat sprites, web layouts, stock searches and format conversion alone.
```

**COMBINATION DOCTRINE.** Four surfaces compose (`workers` for fan-out, `skill`, `pipeline`, Phase 3 `stack`); fill every slot earned (`references/routing-examples.md`). Floor = one real surface: Simple = `skill`; Medium = `skill` + `stack`; Complex = worker (2+ when parts are independent) + 2+ skills + `pipeline` when staged. A pipeline structures phases while `skill` fills its slot; `anti-rationalization-core` and `decisions` always ride in `stack` (`build-dispatch.py` adds `decisions` and its short block on every route, Trivial included); FORCE skill + FORCE pipeline compose. Contradictions keep one: `quick` drops pipeline; `right-size-review.py` (`tier_signal: true`) beats `comprehensive-review`; domain skill beats `workflow` fallback; two pipelines pick outer, nest inner via Step 1c.

**Step 0b: Apply the routing decision** — use `skill`, `pipeline`, `workers`; verify low confidence in `skills/INDEX.json`.

**Skill-greediness gate (HARD — non-negotiable for Simple+).** Null skill → review→review, debug→workflow (systematic-debugging pipeline), refactor→workflow (systematic-refactoring pipeline), audit→review (whole-repo→review), explain→assessment, compare→assessment (component A/Bs→toolkit), plan→workflow, loop→workflow, TDD→testing. Fallback: `workflow`.

**Section validator (before dispatch):**

```
agents = tokens(manifest, "AGENTS:", "SKILLS:")
skills = tokens(manifest, "SKILLS:", "PIPELINES:")
pipelines = tokens(manifest, "PIPELINES:", END)
if route.agent not in agents: route.agent = None
if route.skill not in skills: route.skill = None; record_misroute(...)
route.workers = [w for w in route.workers if w.skill in skills]
if route.pipeline not in pipelines: route.pipeline = None
route.skill ||= "workflow"
```

`[cross-repo]`→`.claude/agents/`. Code→domain skill.

**Step 1: Deterministic safety-net** (`pre-route.py`, AFTER semantic decision; Phase 3 reads its `stack`):

```bash
REQUEST_FILE=$(mktemp); printf '%s' "{user_request}" > "$REQUEST_FILE"
python3 "$SDIR/pre-route.py" --request-file "$REQUEST_FILE" --json-compact; rm -f "$REQUEST_FILE"
```

→ `PRE_ROUTE_RESULT`. **(a) Safety override**: `"confidence":"high"` `force_route` for `pr-workflow` or `security` overrides a disagreeing semantic pick (record `match_type`; keep Step 0 `workers`). **(b) Else**: keep Step 0.

**Step 2: Apply skill override** — task verbs ("review", "debug", "refactor", "TDD") set the skill from Step 0b's gate.

**Step 3: Routing banner** (first visible output)

```
=== ROUTING: [summary] ===
  -> Worker: [main | general-purpose] - [why]
  -> Skill: [name] - [why]
  -> Pipeline: PHASE1 → PHASE2 (if set; pipeline-index.json)
  -> Extra Rigor: [patterns if needed]
Invoking...
```

Trivial: `Classification: Trivial - [reason]`, `Handling directly`. Main-thread Simple: `-> Worker: main - main thread, dispatch does not pay`. Pure Q&A (no edits/mutating tools): compact 1-line route header (`ROUTING: main | <skill> - <why>`).

**Gate**: Worker and skill set, banner shown. Phase 3.

---

### Phase 3: ENHANCE

| Signal | Enhancement |
|---|---|
| Every route, Trivial included | Stack `decisions` (always on): treat Gemini Decisions (Jev fallback) as a roughly 90% map, not the north star; check it only when genuinely unsure (for example on a design, scope, cut, plan, or readiness call) using minimal context and sharp questions that have clear answers |
| Code changes, bug fixes, retries, fallbacks, or runtime paths | Instrument errors, fallbacks, retries, and boundaries with telemetry (structured logs, counters, timings, or reason codes; redact secrets) so issues surface (`build-dispatch.py` injects this on every route) |
| Substantive | Retro knowledge when material |
| "with tests"/"production ready" | `testing` |
| "research needed"/"investigate first" | `research`; fan out per source group |
| Full review or 5+ files, no diff | `review` (Security, BizLogic, Arch) |
| Multi-file review, real diff | `right-size-review.py`; pass tier only if `tier_signal: true` (else all waves). Outranks `comprehensive-review`. |
| Complex implementation | Offer `process` |
| "our rules"/"our standards"/"up to standard"/"polish it"/"improve X" with no skill named | Load `references/standards-resolution.md`: classify the target, load its domain skill and standards, audit → fix → verify |
| "local only"/"no push"/"stay local" | Inject `shared-patterns/local-only.md` + `prompt_presets: ["local-only"]` |
| Explicit scope limit ("only touch X", "minimal diff", "no unrelated refactors") | `prompt_presets: ["strict-scope"]` |
| Read-only audit/inspection ("review only", "read only", "inspect without editing") | `prompt_presets: ["review-only"]` |
| Time-boxed prototype/POC ("quick spike", "throwaway prototype") | `prompt_presets: ["spike"]` |
| End-to-end delivery ("ship it", "open PR and merge when green") | `prompt_presets: ["ship"]` |
| Voice profile (e.g. voice-example-profile) | Stack `writing`; voice-*=profile |
| Knowledge/approval with another person | `workflow` (`skills/process/workflow/references/pl-human-source-elicitation.md`) |
| Observation settles high impact uncertainty | `workflow` (`skills/process/workflow/references/pl-empirical-prototype.md`) |
| Objective with done-criteria / "loop until done" | Stack `workflow` |
| Protected PR/security + Go source operand | Keep `pr-workflow`/`security` primary; stack `programming` |
| Explicit `--deeper` or substantive design/architecture/analysis/benchmark/strategy (Medium/Complex only) | Load `skills/meta/toolkit/references/prompt-engineering.md` (Ambition axes), pass `auto_prompt_presets: ["deeper"]` (or `prompt_presets` when explicit), run the 4-question Depth pass inline, and proceed directly (pause only on `/prompt` or `--shape`). Skip auto `--deeper` on Trivial/Simple mechanical chores. |

Review overlap: real-diff row wins; fallback only without diff. Unresolved decisions, triage, or interviews: `references/interview-and-triage.md`. Check `pairs_with` before stacking; skills with built-in verification gates may suffice.

**Step G: GATHER (Simple+)** — populate Task Spec: unchanged `request_verbatim`, `intent`, `constraints`, verified `files`, `ownership`, `acceptance`, relevant `decisions`/`prior_results`/`gaps`, and `context_mode` (`"summary"`/`"files"`/`"none"`; `references/routing-examples.md`).

**Gate**: Enhancements applied, Task Spec filled. Phase 4.

---

### Phase 4: EXECUTE

Default execution model for Simple+ work: run a bounded **loop** (`execute -> verify`, looping back on `fail`) or a **graph** for multi-step/Complex work, with `builder` escalation (`toolkit`) when a capability `gap` appears. In graph/fan-out runs, the orchestrator holds the graph and hard gates while skills attach only to worker nodes (command `verify` gates carry no skills). Engine, invariants, and CLI: `references/graph-loop-default.md` (`scripts/graph-loop.py`). Pure Q&A and single-file Trivial edits stay direct.

- **Step 0: Creation** — ADR `adr/{name}.md`, `adr-query.py register`, plan.
- **Step 1: Plan & Graph** (Simple+) — `task_plan.md` (skip Trivial). `build-dispatch.py` opens the graph run and prints its commands: finish that run, or `close` it with a reason.
- **Step 1b: Quality-loop** (Medium+ code mod) — `references/quality-loop.md` 14 phases (`general-purpose` + implementation skill; skip non-code/Trivial/Simple).
- **Step 1c: Workflow** — Pipeline pick, Complex without pick, or explicit → `references/workflow-dispatch.md` (with 1b: quality-loop OUTER, workflow in IMPLEMENT).
- **Step 1d: Builder-node escalation** — When `execute` or `verify` hits a missing skill, recurring failure mode, or novel workflow pattern, advance the graph node with `--result gap` so it escalates to a gated `builder` node (`toolkit` Create Skill / reference / `pipeline-scaffolder`) and returns to `verify`.

**Step 2: Invoke worker**

- **Main thread (Trivial; Simple when dispatch does not pay):** `build-dispatch.py` with `{"execution":"main","skill":"<skill|->","complexity":"<trivial|simple>","verify_cmd":"<cmd; omit if none>","task_spec":{"intent":"..."}}` (no model fields; `--no-record` skips telemetry). Load and run the printed skill in-thread.
- **Dispatched workers:** always build `[do-route]` (sole telemetry signal), Skill-tool calls, injections, and budget via `build-dispatch.py` (`references/routing-examples.md`):

```bash
DISPATCH_JSON=$(mktemp); cat > "$DISPATCH_JSON" << 'EOF'
{"skill":"<skill>","pipeline":"<omit if null>","complexity":"<trivial|simple|medium|complex>",
 "model":"<haiku|opus|fable|gemini-*>","context_mode":"summary","provider":"<anthropic|openai|google|antigravity|other>",
 "manual_model_override":false,"health":"-","stack":["s1"],"verify_cmd":"<command whose exit 0 proves the work; omit if none>",
 "write_scope":["<paths or globs the work may change; omit if open>"],"test_edits":["<existing tests the task must change; omit if none>"],
 "task_spec":{"request_verbatim":"<unchanged>","intent":"...","constraints":"...","decisions":"...","prior_results":"...","gaps":"...","acceptance":"<cmd> -> <expected>","files":"<paths>","ownership":"<scope>"},
 "flags":{"worktree":false,"local_only":false,"thinking_override":null},"token_remaining":480000}
EOF
python3 "$SDIR/build-dispatch.py" --json-file "$DISPATCH_JSON"; rm -f "$DISPATCH_JSON"
```

**PR work briefs:** put in `constraints`: commit locally, report SHA, never push/open PR without coordinator go-ahead. **Fallback:** `[do-route] agent=general-purpose skill={s|-} complexity={c}[ pipeline={p}] health=- model={m|-}` + inline Task Spec.

**Model choice.** Set `model` from the task type, not `inherit`. Pass the same `model` on every Agent call, including Explore and Plan.

| Task type | Model / effort |
|---|---|
| read-only gathering: locate, lookup, cite lines, excerpts, research fetch, log reading | haiku |
| code writing and edits, debugging, features, refactors, planning, research synthesis, reviews that decide, decisions, no row fits | opus / medium, then high |
| high-risk: auth, data, security, concurrency, irreversible | opus / medium, then high |
| the user asked for Fable, or Opus at high fell short | fable / medium, then high |

Opus runs at medium effort by default; use high only as an escalation step. Escalate on a failed objective check: verify, then effort up one level (max high), then next model: haiku → opus/medium → opus/high → fable/medium → fable/high. Tiers, overrides, `inherit`, and history: `skills/meta/do/references/model-selection.md`.

**Antigravity (`agy`) / Google AI:** if `detect-workflow-capability.py` reports `harness="antigravity"`, load `references/antigravity-execution.md`, set `provider="google"`, discover live session/CLI IDs via `agy models` (`scripts/discover-agy-models.py`, including `Orchestrator (Neon)` and `gemini-4-neon-*`), and respect the 3-surface model contract (session/CLI IDs for telemetry/CLI vs `invoke_subagent`/`run_workflow` tier enum `inherit|flash_lite|flash|pro`). Run Trivial/Simple in-thread unless dispatch pays; dispatch Medium+ or parallel work via `invoke_subagent` / `run_workflow` (or `swarm` only when the user invoked `/swarm`).

Marker records requested selection, not observed identity; use scripts for deterministic work; keep Codex prompts read-only/public unless required. Complex (3+ sources) matrix: `references/routing-examples.md`.

**Step 3: Multi-part / fan-out** — deps sequential; independent parallel (`references/workflow-dispatch.md`). One `build-dispatch.py` call + one `general-purpose` dispatch per worker in one message (`references/routing-examples.md`); writers sharing a repo claim their scopes (`references/scope-claims.md`). Complex 2+ worker report → one self-review pass (`skills/shared-patterns/report-self-review.md`, `model: opus`, no marker).

**Step 4: Auto-Pipeline Fallback** (no match, Simple+) — `workflow` + `auto-pipeline`. None → closest+`workflow`. Never empty skill.

**Lazy-completion check.** "Done" on enumerable scope → compare; short → reject, re-dispatch (`references/lazy-completion-detector.md`). Re-dispatch → route failure.

**Gate**: Verify the delivered result in context. For substantial work apply `skills/process/craft/SKILL.md` within the chosen route. Compare the real outcome and an adjacent case, resolve material gaps in scope and report evidence. The coordinator checks the integrated result after fan-out.

---

### Routing telemetry (automatic)

Hooks record routing; on route failure or figure re-derivation → `references/routing-telemetry.md`.

## Error Handling

On routing error → `references/error-handling.md`.

## References

- `references/{interview-and-triage,prompt-compiler,routing-examples,progressive-depth,antigravity-execution,graph-loop-default}.md`
- `skills/INDEX.json`, `skills/process/workflow/references/pipeline-index.json`, `scripts/routing-manifest.py`, `scripts/graph-loop.py`
