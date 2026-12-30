# Explicit model selection

Canonical model policy for `build-dispatch.py` and every Agent call. The `/do` router carries a compact copy; `docs/REFERENCE.md`, and `model-task-fit.md` point here. Evidence and history: `skills/meta/d/references/model-task-fit.md`. The builder produces a prompt; the dispatcher must apply that instruction.

## Model choice

Set `model` from the task type, not `inherit`. Pass the same `model` on every Agent call, including Explore and Plan.

| Task type | Model / effort |
|---|---|
| read-only gathering: locate, lookup, cite lines, excerpts, research fetch, log reading | haiku |
| code writing and edits, debugging, features, refactors, planning, research synthesis, reviews that decide, decisions, no row fits | opus / medium, then high |
| high-risk: auth, data, security, concurrency, irreversible | opus / medium, then high |
| the user asked for Fable, or Opus at high fell short | fable / medium, then high |

Sonnet is no row's default. When the user names a model for the task ("use fable for everything"), pass that model on every dispatch with `manual_model_override=true`.

Tiers (`model_policy`): low-risk = haiku/low (read-only gathering only), standard = opus/medium, high-risk = opus/medium, max-power = fable/high. Opus runs at medium effort by default; use high only as an escalation step. Opus starts at medium on every row and tier, high-risk included. opus/high is no tier's default: reach it as an explicit pick (`model: "opus"`, `model_effort: "high"`, no `model_policy`) or as the step after a failed opus/medium attempt. `max-power`, fable/max, opus/max, and explicit opus/xhigh need `manual_model_override=true`; test fable at high before opus/xhigh. Use `inherit` only when no row or tier fits and the session model is acceptable.

Escalate on a miss, when an objective check fails (tests, `tsc`, `ruff`, acceptance command) or a Jev blocker Noul is at least 0.6. In order: (1) give the agent a way to verify (test, build, script); (2) raise effort one level, up to high; (3) move to the next model up at a lower effort: haiku → opus/medium → opus/high → fable/medium → fable/high. Never raise opus past high before trying fable.

Fable at high scores about the same as Opus at max for about half the cost per task. Effort cannot add knowledge a model lacks.

## Anthropic policy (2026-11-09)

`scripts/build-dispatch.py` enforces this table for `provider="anthropic"`, the default.

| `model_policy` | Selection | Use for |
|---|---|---|
| deterministic | no LLM | Run the script directly. |
| low-risk | `haiku` / `low` | Read-only gathering only. An Opus thread judges the result. |
| standard | `opus` / `medium` | Code, edits, debugging, deciding reviews, decisions, and any task no other row fits. |
| high-risk | `opus` / `medium` | Auth, data, security, concurrency, irreversible changes. |
| max-power | `fable` / `high` | The user asked for Fable, or Opus at high fell short. State the justification in task_spec intent. |

### Prices

Anthropic list price in USD per 1M tokens, 2026-11-09. Every model has a 1M-token context and a 128K-token maximum output. `scripts/agent-scheduler.py` uses the input and output columns for cost estimates.

| Alias | Model | Input | Output | Cache read |
|---|---|---|---|---|
| `haiku` | Haiku 5.5, prompt up to 100K tokens | 0.10 | 0.50 | 0.01 |
| `haiku` | Haiku 5.5, prompt over 100K tokens | 0.50 | 2.50 | 0.05 |
| `sonnet` | Sonnet 5.5 | 2.00 | 10.00 | 0.10 |
| `opus` | Opus 5.5 | 4.00 | 20.00 | 0.20 |
| `fable` | Fable 5.2 | 8.00 | 40.00 | 0.20 |

## Override rules

`scripts/build-dispatch.py` owns accepted model names, provider policies, effort validation, and override rules. Set `provider` from the actual harness, not the first installed scripts directory. `model_policy` selects the provider's table; provider `other` requires a supported explicit model instead. `deterministic` means run a script, not an LLM dispatch.

- **User per-task override:** when the user names a model for the task ("use fable for everything"), pass that `model` with `manual_model_override=true` on every dispatch. The builder accepts it for every model, `inherit` included, and records the model in the route marker.
- `max-power` requires `manual_model_override=true`.
- A model or effort different from a named policy's choice requires `manual_model_override=true`. A different model also requires an explicit `model_effort`. So `model_policy: "high-risk"` with `model_effort: "high"` is rejected without the override; the error names the explicit `opus`/`high` pick.
- Explicit `haiku`, `sonnet`, `opus`, and `fable` need no override, with two exceptions. `opus`/`xhigh` requires `manual_model_override=true`: test `fable` at high first. `opus`/`max` and `fable`/`max` require `manual_model_override=true`.
- `inherit` takes no `model_policy` and no `model_effort`.
- Explicit GPT choices require effort and manual override. GPT-5.5 requires manual override.
- Claude effort is advisory when the agent tool has no effort parameter. Only pass options the tool supports.
- Cross-provider calls remain deliberate, explicit choices. Do not infer a cross-provider upgrade from historical scores.
- A route marker records a requested selection. It does not establish which model ran. Report actual identity only from harness execution metadata.

## Historical measurements and policy tables

DeepSWE measurements of earlier Claude models (Opus 4.8, Sonnet 5), kept because `test_build_dispatch.py` reads them. They say
nothing about Opus 5.5, Sonnet 5.5, or Fable 5.2; no DeepSWE run exists for those.

Measurement cells: Pass@1 / average USD per task / output tokens / steps. Higher Pass@1 is better; the other values are lower-is-better.

| Variant | max | xhigh | high | medium | low |
|---|---|---|---|---|---|
| Opus-4.8 (prior measurement) | 59 / 13.22 / 135k / 120 | 54 / 8.01 / 86k / 95 | 52 / 4.28 / 50k / 73 | 49 / 3.44 / 41k / 66 | 41 / 2.29 / 29k / 54 |
| Sonnet-5 (prior measurement) | 54 / 26.40 / 214k / 268 | 50 / 11.89 / 121k / 186 | 48 / 7.43 / 87k / 147 | 40 / 4.08 / 57k / 108 | 31 / 2.19 / 36k / 77 |

The `provider="openai"` table. It follows the CLI's own model descriptions and has not been measured:

| Task class | Selection |
|---|---|
| deterministic | no LLM: run the script directly |
| low-risk | `gpt-6-luna` / `high` |
| standard | `gpt-6-sol` / `high` |
| high-risk | `gpt-6-astra` / `high` |
| max-power | `gpt-6-astra` / `max`; `manual_model_override=true`; state justification in task_spec intent |

`codex debug models` lists what the account can run. `gpt-5.6-sol`, `gpt-5.6-terra`, and `gpt-5.5` are no longer served: `codex exec` can exit 0 having built nothing. Before a Codex or Antigravity worker, run `scripts/external-agent.py probe --provider codex|agy`; exit 3 means it cannot work on this machine.

## Google AI / Antigravity CLI (`provider="google"` or `"antigravity"`)

Gemini always runs on Neon: every Gemini call runs Gemini 4 Neon unless the user names another model. Antigravity separates model selection across three surfaces:

1. **Session / CLI (`agy --model`, `/model`, `/effort`, `build-dispatch.py` telemetry):** Discover live IDs with `agy models` (`scripts/discover-agy-models.py`). Default tiers map to `gemini-4-neon-low|medium|high|xhigh`. For mixed-complexity sessions, recommend `Orchestrator (Neon)` (`gemini-pro-orchestrator-neon`), which pairs a planner (Neon/Carbon/Opus 5.5) with an executor (Hydrogen/Neon/Sonnet 5.5) in-turn; `/effort` does not apply to Orchestrator.
2. **Subagents & Dynamic Workflows (`invoke_subagent.Model`, `run_workflow` `agent(model=...)`):** Accepts only the tier enum `inherit | flash_lite | flash | pro` (default `inherit` on Neon sessions so workers stay on Neon; custom `.agents/agents/*.md` frontmatter accepts `inherit | flash | pro`).
3. **Swarm (`swarm` tool, only inside `/swarm`):** Accepts exact model IDs or display names from `swarm(action="models", all=true)`.

See `skills/meta/do/references/antigravity-execution.md` for full 3-surface and Orchestrator rules.

| Task class | `build-dispatch.py` telemetry ID | `invoke_subagent` / `run_workflow` `Model` | Why |
|---|---|---|---|
| deterministic | no LLM | — | Run the script directly. |
| low-risk | `gemini-4-neon-low` / `low` | `inherit` (or `flash_lite` / `flash` for high-volume scouting) | Fast mechanical edits, lookups, scouting, formatting. |
| standard | `gemini-4-neon-medium` / `medium` | `inherit` | Standard feature work, debugging, and test implementation. |
| high-risk | `gemini-4-neon-high` / `high` | `inherit` (or `pro`) | Multi-file architecture, concurrency, security-critical paths. |
| max-power | `gemini-4-neon-xhigh` / `xhigh` | `inherit` (or `pro`) | `manual_model_override=true`; escalation tier after an objective verification miss. |
