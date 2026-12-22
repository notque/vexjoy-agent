---
name: codex
description: "Run benchmark-selected GPT-5.6 work through the Codex CLI."
user-invocable: false
compatibility: "Requires codex CLI on PATH; /do supplies the selected GPT-5.6 model and reasoning effort."
routing:
  force_route: true
  triggers:
    - through codex
    - codex exec
    - dispatch to codex
    - run on codex
    - codex analysis
    - gpt-5.6
  pairs_with:
    - data
    - pr-workflow
  complexity: Medium
  category: meta
  not_for: "a Codex second-opinion review of a diff or PR (use pr-workflow)"
---

# Codex — the GPT-5.6 Execution Lane

Run a GPT-5.6 task through the Codex CLI (`codex exec`) and return the result. This file is the canonical home of `codex exec`
mechanics. The Agent tool's `model` parameter covers Claude models only, so GPT work needs this lane.

Under Claude Code, use it only on explicit request or cross-provider escalation, never as the automatic default.

| Existing flow | Where |
|---|---|
| PR or code review via codex (`codex exec review`, finding triage) | `skills/process/pr-workflow/references/codex-review.md` |
| Second-opinion review framing, severity, synthesis | `skills/review/review/SKILL.md` |

## Phase 1: DECIDE — does this task belong on GPT-5.6?

Policy mirror — canonical copy: `skills/meta/do/references/model-selection.md` (edit there first, then here). It also holds the measured scores, costs, tokens, and steps behind each pick.

| Task class | Model / effort |
|---|---|
| Low-risk assistance | `gpt-5.6-terra` / `high` |
| Standard implementation | `gpt-5.6-sol` / `high` |
| High-risk implementation or review | `gpt-5.6-sol` / `xhigh` |
| Exceptional explicit escalation | `gpt-5.6-sol` / `max` |

Run deterministic work as scripts, not through Codex. The `/do` model policy selects the lane and passes model plus effort. Legacy GPT-5.5, all Luna choices, and the other non-default GPT-5.6 settings are manual-only; do not substitute them automatically.

You may escalate when the output misses the bar, but `max` needs an explicit override.

**Gate**: task has a GPT-5.6 policy selection. Otherwise route to scripts or the policy's Claude pick and stop here.

## Phase 2: WRAP

- The calling agent already holds the task context: run `codex exec` from Bash.
- Fan-out: one thin Claude wrapper agent (`model: "opus"`) per data source writes the prompt, runs it, and returns the result.
- Under the Codex harness it is reversed: Claude models need the wrapper.

Run `command -v codex` first. If it is absent, use the policy's Claude pick (`model: "opus"` for code work) and say in one line
which lane ran.

## Phase 3: PROMPT — write a self-contained prompt

Codex sees no conversation history. Give the context, the task with file paths, and the exact output format. Point it at files
instead of pasting content.

**Prompt hygiene (hard rule)**: codex prompts leave the machine. Send only public content — secrets, credentials, and private component names (anything from the installed index in `~/.claude/vexjoy/index/`, overlay skills, or other local-only inventories) stay out. Run the deterministic scan on the prompt text before executing:

```bash
printf '%s' "$PROMPT" | rg -n "Bearer|Authorization|token|secret|api[_-]?key|password|PRIVATE KEY" && echo "HYGIENE VIOLATION"
```

On a hit or a private component name, scrub the prompt if the task survives without it. Otherwise send the task to a Claude model.

## Phase 4: RUN

Pass the policy-selected model and effort explicitly. Do not rely on a local default that can silently select a deprecated model.

**Read-only work (investigation, data analysis):**

```bash
TMPFILE=$(mktemp)
codex exec -m "$CODEX_MODEL" -c "model_reasoning_effort=\"$CODEX_EFFORT\"" -s read-only --skip-git-repo-check -o "$TMPFILE" "$(cat <<'PROMPT'
[self-contained prompt]
PROMPT
)"
cat "$TMPFILE"
```

**Write tasks (clear-spec implementation, migrations):** drop `-s read-only`; run from the target repo's working directory; review the diff (`git status --short`, `git diff`) before committing anything.

**Reviews:** use `codex exec review` via the pr-workflow codex-review flow (table above), not a hand-rolled prompt.

**Gate**: exit code 0 and the output matches the requested format. On a non-zero exit, report stderr and stop: these are auth, API
or prompt-length failures that a blind retry does not fix. Check the output against counts, file lists or tests before you pass
it on. State the model and effort in the result.

## Error handling

- **bwrap error or `Failed RTM_NEWADDR`:** the sandbox fails in some containers and VMs. For read-only work, retry without
  `-s read-only` only if the environment already sandboxes the run. `-s read-only` and
  `--dangerously-bypass-approvals-and-sandbox` are mutually exclusive.
- **Output missing or cut off in the `-o` file:** shorten the prompt, or capture stdout.
