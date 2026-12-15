# Antigravity CLI (`agy`) & Google AI (Neon) Execution Reference for `/do`

Use this reference when `/do` (or `/d`) runs inside Antigravity CLI (`agy`) or with Google AI models. Gemini always runs on Neon: every Gemini tier runs Gemini 4 Neon (`gemini-4-neon-low|medium|high|xhigh`) unless the user names another model.

---

## 1. Runtime Detection & Live Model Discovery

Detect the active harness and live models before Phase 4 dispatch:

```bash
python3 "$SDIR/detect-workflow-capability.py"
# -> {"harness": "antigravity", "workflow_capable": true}
python3 scripts/discover-agy-models.py
```

- **`agy models`**: queries live session/CLI model IDs and aliases (`Orchestrator (Neon)`, `gemini-4-neon-*`, etc.).
- **Inside `/swarm`**: call `swarm(action="models", all=true)` to list exact worker model names.
- **Effort check**: `agy -p "/effort" --output-format json` inspects current session effort.
- **Skill injection**: Antigravity has no callable `Skill` tool. Pass each worker the prompt from `scripts/build-dispatch.py`, which instructs it to read `~/.gemini/config/skills/<skill>/SKILL.md` (or `.agents/skills/<skill>/SKILL.md`). Every prompt also carries the always-on `decisions` block and `decisions` in the marker stack; on first real use the worker reads `~/.gemini/config/skills/decisions/SKILL.md`.

---

## 2. The 3-Surface Model Contract & Orchestrator Model

Antigravity separates model selection across three distinct surfaces. Never pass a session/CLI model string to `invoke_subagent` or `run_workflow`.

| Surface | Accepted values | Default on Neon sessions | Notes |
|---|---|---|---|
| **Session / CLI & `build-dispatch.py` telemetry** | Live IDs from `agy models` (`gemini-4-neon-low\|medium\|high\|xhigh`, `gemini-pro-orchestrator-neon`) | `gemini-4-neon-medium` | `provider="google"` (or `"antigravity"`) in `build-dispatch.py` |
| **Subagents & Dynamic Workflows** (`invoke_subagent.Model`, `run_workflow` `agent(model=...)`) | Strictly `inherit \| flash_lite \| flash \| pro` | `inherit` (stays on Neon) | Custom `.agents/agents/*.md` frontmatter accepts `inherit \| flash \| pro` |
| **Swarm** (`swarm` tool, only inside `/swarm`) | Exact IDs/display names from `swarm(action="models", all=true)` | Unset (inherits coordinator) | Never call `swarm` unless the user invoked `/swarm` |

### 2.1 Policy Tiers (`provider="google"`)

| `model_policy` | `build-dispatch.py` telemetry ID | `invoke_subagent` / `run_workflow` `Model` | When to select |
|---|---|---|---|
| `low-risk` | `gemini-4-neon-low` / `low` | `inherit` (or `flash_lite` / `flash` for high-volume scouting) | Lookups, mechanical edits, formatting, read-only scouting |
| `standard` | `gemini-4-neon-medium` / `medium` | `inherit` | Feature work, standard debugging, unit/integration tests |
| `high-risk` | `gemini-4-neon-high` / `high` | `inherit` (or `pro`) | Multi-file refactors, concurrency, security paths, architecture |
| `max-power` | `gemini-4-neon-xhigh` / `xhigh` | `inherit` (or `pro`) | Escalation after a miss (`manual_model_override: true`) |

### 2.2 Orchestrator Model (`Orchestrator (Neon)`)

`Orchestrator (Neon)` (`gemini-pro-orchestrator-neon`) pairs a planner (Neon / Carbon / Opus 5.5) with an executor (Hydrogen / Neon / Sonnet 5.5) inside a single turn.

- **Recommend `Orchestrator (Neon)`** for mixed-complexity sessions that alternate between planning/judgment and multi-file mechanical execution. Note that `/effort` does not apply to `Orchestrator (Neon)`.
- **Recommend standalone Neon / Carbon** for pure deep reasoning, architecture, or security audits where single-model continuity matters.
- **Recommend Hydrogen** for fast, cost-sensitive, well-scoped mechanical implementation.

### 2.3 Execution Tiers & Dispatch Invariants

Main thread runs Trivial and Simple work directly (loading the skill in-thread to avoid ~20k-token cold starts). Pure Q&A with zero edits answers in-thread with a 1-line route note. Dispatch workers for Medium+, parallel fan-out, ~5+ files, worktree isolation, read-only scouting, or an overlay agent.

- **Context Gathering Boundary (Phase 3 Step G)**: Reading `git status -s` / `git branch` and ≤5 files in-thread is allowed to populate the Task Spec (`skills/meta/do/SKILL.md#L27`).
- **Plan Approval Continuation Protocol**: When the user approves a plan/artifact (`proceed`, `continue`), immediately resume that plan; never collapse multi-agent streams or restart single-agent routing.
- **No Multi-Subagent Collapse Rule (HARD)**: When a plan defines multiple subagents, invoke each individually via `invoke_subagent` or `run_workflow`; never collapse them into one prompt.

---

## 3. Multi-Agent Orchestration Selector

Respect the hard boundary between **agent-callable tools** and **user-only slash commands**:

- **Agent-callable tools**: `invoke_subagent`, `define_subagent`, `send_message`, `manage_subagents`, `run_workflow`, `ask_question`, `update_steps`, `schedule`, and `swarm` (*only* when the user explicitly invoked `/swarm` or a skill requires it).
- **User-only slash commands** (recommend by name, never invoke): `/swarm`, `/boost`, `/teamwork`, `/goal`, `/plan`, `/grill-me`, `/browser`, `/compact`, `/diff`, `/fork`, `/rewind`, `/btw`, `/schedule`, `/learn`, `/model`, `/effort`, `/skills reload`.

### 3.1 Official 5-Pattern Comparison

| Pattern | Plan Tier | Coordination Model | When `/do` Dispatches vs Recommends |
|---|---|---|---|
| **Orchestrator** (`Orchestrator (Neon)`) | Pro / Ultra | In-turn planner + executor pairing | User-selected via `/model`; `/do` recommends it for mixed planning + execution |
| **Subagents** (`invoke_subagent` + `define_subagent`) | All | Hub-and-spoke; parent owns state & synthesis | `/do` dispatches directly for Medium+ single workers or parallel fan-out |
| **Dynamic Workflows** (`run_workflow`) | All | Deterministic Python DAG (`phase`, `parallel`, `pipeline`) | `/do` dispatches directly for named pipelines or Complex staged fan-out |
| **`/swarm`** (`swarm` tool) | Ultra / Pro (quota) | Shared message board; persistent peer workers | User-only `/swarm` trigger; `/do` uses `swarm` only if `/swarm` is active |
| **`/boost`** & **`/teamwork`** | Ultra / Pro | Multi-perspective deep work (`/boost`) or team-scale autonomy (`/teamwork`) | User-only; `/do` recommends `/boost` for high-stakes design/review and `/teamwork` for project-scale teams |

### 3.2 Custom Subagents, `define_subagent`, & Workspace Isolation

Antigravity loads declarative custom subagents from `~/.gemini/config/agents/*.md` and `.agents/agents/*.md` (shipped: `vexjoy-implementer.md`, `vexjoy-reviewer.md`, `vexjoy-scout.md`), alongside built-ins (`self`, `research`, `image-generator`) and runtime `define_subagent` personas (`python3 scripts/build-subagent-spec.py --skill <skill> --format define_subagent`).

- **Main thread**: work in the attached workspace folder. With none attached, ask for the repo path, then start each `run_command` with `Set-Location <repo>` (PowerShell) or `cd <repo> &&`; keep edits in that checkout, never in a new sibling folder or clone.
- **`Workspace="branch"`**: Isolated clone/branch. Use only for parallel implementers editing files concurrently.
- **`Workspace="share"`**: Isolated working copy sharing repo storage. Use for lightweight parallel builds/edits.
- **`Workspace="inherit"`**: Parent workspace. Default for read-only reviewers (`review`, `security`), scouts (`research`), and sequential single-worker tasks.

### 3.3 Reactive Wakeup, Continuation, & Circuit Breaker

- **Zero Polling Rule (HARD)**: `invoke_subagent` is asynchronous. Never poll or `sleep`; end your turn or do independent work and Antigravity wakes you on reply.
- **Continue via `send_message`**: Pass `Recipient="<conversationId>"` for follow-up fixes or retries instead of spawning a duplicate subagent.
- **Circuit Breaker (`manage_subagents`)**: Use `manage_subagents(Action="list")` to inspect live workers and `manage_subagents(Action="kill", ConversationIds=[...])` if a worker loops or hits the 3-strike failure limit.

---

## 4. Dynamic Workflows (`run_workflow`)

When `run_workflow` is in your tool list and Phase 2 picks a pipeline or Complex fan-out, invoke `skills/process/workflow/references/fan-out-workflow.py` via `ScriptPath` + `Args`:

```python
run_workflow(
    ScriptPath="skills/process/workflow/references/fan-out-workflow.py",
    Args={"scope": scope, "tier": pick_tier, "roster": roster},
    Description="Execute staged fan-out workflow",
)
```

Local Python modules are not importable inside inline `Script:` strings; keep reusable orchestration in `ScriptPath` scripts. Exact workflow primitives:

- `phase(name)`: Declares a named workflow phase in the UI.
- `log(*args)`: Emits structured progress logs to the workflow output.
- `await agent(prompt, schema=..., role=..., type_name="self"|"research"|..., workspace="inherit"|"branch"|"share", model="inherit"|"flash_lite"|"flash"|"pro")`: Spawns a worker and validates output against `schema`.
- `await parallel(items, fn)`: Maps `fn` across `items` concurrently (for example, `await parallel(perspectives, lambda p: agent(...))`).
- `await pipeline(items, fn)`: Runs `fn` sequentially across `items`, passing prior output forward.
- `await trajectory(last=..., types=..., tools=...)`: Reads recent execution events for quality-gate checks.
- `call_tool(name, **args)`: Invokes a deterministic host tool directly from Python.

Include the `[do-route]` marker from `build-dispatch.py` at line start inside each worker `prompt` so `hooks/agy-hook-adapter.py` and `hooks/routing-decision-recorder.py` record telemetry.

---

## 5. `/goal`, `update_steps`, `ask_question`, and Session Hygiene

- **`/goal` cooperation**: When `/goal` (or `<afk-mode>`) is active, maintain `<appDataDir>/brain/<conversation-id>/task.md`, wait for all helper subagents, and never stop on an artificial turn cap. The `Stop` hook blocks completion until every checklist item has fresh verification output. Emit `<!-- GOAL_COMPLETE -->` only after all gates pass; emit `<!-- GOAL_CANCELLED -->` only on explicit user cancellation.
- **`update_steps` & `ask_question`**: Call `update_steps` in parallel with the first tool call of each phase (3–8 steps, one `in_progress` at a time, all `done` before the final reply). Use `ask_question` in Phase 3 for structured multi-choice interviews (unnumbered options, `(Recommended)` first).
- **Cross-surface skill discovery**: Antigravity discovers skills from `~/.gemini/config/skills/` and `.agents/skills/` within a 20,000-token customization budget and a 24 KB preloaded body limit. Remote Agents require repo-local `.agents/skills/` to access custom skills. Recommend `/compact` between phases when context grows tight, and `/learn` after durable corrections.

---

## 6. Best Practices & Sandbox Discipline

1. **Sandbox-first `run_command`**: Run commands with `BypassSandbox: false` first. Keep command shapes prefix-matchable (`git`, `pytest`, `python3`), avoid unnecessary `$(...)` or `env`/`eval` wrappers, and split network calls from local test steps.
2. **Exact tool & symbol grounding**: Use `file://` Markdown links for referenced files (`[build-dispatch.py](file:///abs/path/scripts/build-dispatch.py#L1-L50)`). Use `read_file`, `edit_file`, and `write_file` instead of shell `cat`/`sed`/`awk` so `PostToolUse` hooks fire deterministically.
3. **Writing style precedence**: Follow `AGENTS.md`: **Completeness floor** > **Google DevDocs style** > **Dense-Complete conciseness**.

---

## 7. Gemini Turn-1 Routing Invariants & Hook Enforcement

Gemini models have a strong function-calling bias; enforce Turn-1 routing before mutating tools:

1. **Turn-1 Output Invariant**: Emit the `/do` CLASSIFY and ROUTING banner as user-facing text before calling any mutating tool (`edit_file`, `write_file`, mutating `run_command`). Pure Q&A with zero edits may use a 1-line route note. Read-only inspection (`read_file`, `git status`) is allowed before the banner. Never emit retroactive banners at the end of a run.
2. **Mechanical Enforcement**: `hooks/gemini-turn-gate-userprompt.py` (`PreInvocation`) initializes routing state; `hooks/pretool-routing-gate.py` (`PreToolUse`) blocks mutating calls until the banner is emitted. `invoke_subagent` and `run_workflow` satisfy routing requirements immediately.

### 7.1 Anti-rationalization gates

| Model assertion | Required gate behavior |
| :--- | :--- |
| "Execute tools first, print routing banner at end" | **BLOCKED.** Emit the routing banner in Turn 1 before mutating tools. |
| "I can execute this Medium/Complex task in-thread without dispatching" | **BLOCKED.** Only Trivial and Simple run in-thread; dispatch Medium+ or whenever delegation pays. |
| "Task planned multiple subagents, but I can collapse them into one" | **BLOCKED.** Invoke each planned subagent individually via `invoke_subagent` or `run_workflow`. |
| "Artifact review approved the plan, so re-route as single-agent /do" | **BLOCKED.** Plan approval executes the planned subagents immediately. |
| "Complex task with multiple subtasks fits one subagent" | **BLOCKED.** Fan out 2+ failures or 3+ subtasks via `invoke_subagent` (`Workspace="branch"\|"share"`), `run_workflow`, or `swarm` (only inside `/swarm`). |
| "Code looks correct, skip tests" / "Trivial change, skip proof" | **BLOCKED.** Run checks, inspect exit codes, and report concrete execution proof. |

---

## 8. Antigravity Lifecycle Events & Hooks Integration

VexJoy maps Antigravity lifecycle events through `hooks/agy-hook-adapter.py` (with `ANTIGRAVITY_AGENT=1` / `ANTIGRAVITY_CONVERSATION_ID`):

| Antigravity Hook | Lifecycle Trigger | VexJoy Integration & Behavior |
|---|---|---|
| **`SessionStart`** | Session initialized | Reads operator profile, clears stale caches, injects session context. |
| **`PreInvocation`** | Model turn starts | Drains deferred context, enforces Turn-1 routing invariant, verifies gates. |
| **`PreToolUse`** | Before tool execution | Enforces `allow`/`deny`/`ask`, blocks pre-route mutations, checks push gates, gates `swarm` to `/swarm` sessions. |
| **`PostToolUse`** | After tool execution | Captures errors (`on_tool_error`), records `[do-route]` telemetry (`invoke_subagent`, `run_workflow`, `swarm`), queues advisory context. |
| **`PostInvocation`** | Model finishes turn | Evaluates `terminate` vs `force_continue` and updates turn counters. |
| **`Stop`** | Session completion attempt | Blocks early stop if `/goal` checklist items or verification gates remain incomplete. |
