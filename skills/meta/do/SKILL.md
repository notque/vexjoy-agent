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

Pick the skill, name the check that proves the work, open the run, and finish it.
A pure question or a one-file trivial edit needs none of this: do it, with a one-line route note.

## 1. Pick

Print the safety check and the skill list, on every request except a pure question. Pick from that list by what the user
wants done, not by matching words. The list your runtime shows can hold bare names, so do not pick from it alone.

```bash
SDIR="${HOME}/.claude/scripts"; for d in .gemini .hermes .factory .codex .reasonix; do [ -d "$SDIR" ] || SDIR="${HOME}/$d/scripts"; done
REQUEST_FILE=$(mktemp); cat > "$REQUEST_FILE" << 'REQUEST_END'
{user_request}
REQUEST_END
python3 "$SDIR/pre-route.py" --request-file "$REQUEST_FILE" --json-compact
bash "$SDIR/get-routing-manifest.sh" --request-file "$REQUEST_FILE"
```

A `"confidence":"high"` `force_route` to `pr-workflow` or `security` wins over your pick. Add the `stack` it returns to yours.
If the check fails to run, say so and fix the path; do not go on without it.

Shell variables do not last between calls. Every block here sets `SDIR` again; do the same for commands the scripts print.

**Routing rules (ALL apply):**

- `skill` is one real skill name. `stack` holds the skills that ride along, or nothing. Attach a skill only when the work
  needs its instructions; each one costs context.
- A method skill (`testing`, `review`, `debugging`, `security`) and a domain skill (`programming` for Go and Python, `frontend`,
  `game-dev`, `decisions` for programs that call Jev) go together: one in `skill`, the other in `stack`. "Write Go tests" is
  `testing` with `programming`. A bug fix that adds a test is `debugging` with `testing`.
- Something is broken, slow, or flaky and the cause is unknown: `debugging`, with the skill for the broken thing in `stack`.
- A refactor: `workflow`, with the domain skill in `stack`. No fit at all: `workflow`.
- Intent decides, not words. "Push my changes" is `pr-workflow`; "push back on this plan" is not. Reviewing a diff for
  vulnerabilities is `security`; reviewing it with no security word is `review`.
- "Improve X" means edit X with its own skill. `improve` is for audits and handoff plans only.
- "Our standards", "up to standard", or "polish it": load `references/standards-resolution.md`.
- Rigid props, rigs, motion, live gameplay work, or multiplayer in a game: `game-dev`, which picks its own tool. If a project or
  method skill leads the job, put `game-dev` in `stack`.
- `pipeline` is for staged work and is usually empty. Common ones: `comprehensive-review` (review with no diff or a very large
  one), `pr-pipeline`, `quality-loop`, `systematic-refactoring`, `domain-research`, `toolkit-improvement`. All of them:
  `references/pipeline-index.json` in the `workflow` skill.
- Independent parts on separate files: one worker each. Parts that share a file or depend on each other: one worker. When a plan
  names several workers, dispatch each one.

**Section validator (before dispatch):** a name that is in neither the skill list nor the pipeline index is an error. Fix the
pick; never invent one. A built-in or plugin skill is not in the toolkit index, so the dispatch script refuses it: load it
directly and put `workflow` in `skill`.

## 2. Run

- **trivial:** one named file, one obvious edit. **simple:** 1-3 files. **medium:** more files, or a design choice.
  **complex:** independent parts or stages. If you are unsure, go one up.

Do small work in this thread. Dispatch a `general-purpose` worker when parts are independent, when the reading would flood
this thread, or when you need a reviewer who has not seen your conclusion.

`build-dispatch.py` opens the run and prints the exact commands, the worker preamble, and the rules it enforces.
Paste its output into the worker prompt unchanged.

```bash
SDIR="${HOME}/.claude/scripts"; for d in .gemini .hermes .factory .codex .reasonix; do [ -d "$SDIR" ] || SDIR="${HOME}/$d/scripts"; done
DISPATCH_JSON=$(mktemp); cat > "$DISPATCH_JSON" << 'EOF'
{"execution":"main","provider":"<anthropic|openai|google|antigravity|other>","skill":"<skill>","stack":["<skill>"],"pipeline":"<omit if none>","complexity":"<trivial|simple|medium|complex>",
 "verify_cmd":"<command whose exit 0 proves the work; omit if none>",
 "write_scope":["<paths the work may change; omit if open>"],"test_edits":["<existing tests the task must change; omit if none>"],
 "task_spec":{"request_verbatim":"<unchanged>","intent":"...","constraints":"...","acceptance":"<cmd> -> <expected>","files":"<paths>"}}
EOF
python3 "$SDIR/build-dispatch.py" --json-file "$DISPATCH_JSON" && rm -f "$DISPATCH_JSON"
```

For a worker, drop `"execution":"main"` and add `"model"` and `"context_mode":"summary"`. Pass the same `model` on the Agent
call, Explore and Plan included. Add `"flags":{"worktree":true}` when it needs its own worktree, and `"agent":"<name>"` when an
installed private agent fits the work. Then finish the run it opened: `run-check` until the check passes,
or `close` it with a reason. A missing capability is `--result gap`. Engine: `references/graph-loop-default.md`.

- Before substantial work, demonstrate the simplest direct approach and compare the actual user outcome; don't automate an unproven approach. Use the strategy review command printed by the graph. Without a graph, record it in one line. If a direct trial is unavailable or outside scope, say why.
- Choose `verify_cmd` before you start. It must fail if the work is not done. A mechanical check is evidence, not a replacement for viewing or exercising a subjective result. After two failed attempts, stop retrying and review the premise; choose a materially different approach or close.
- **Medium and complex builds are blind by default.** The dispatch prints the steps: two agents build apart, a hidden check
  runs on both, two fresh agents review them unnamed, and only a bug that reproduces counts. The run cannot finish without
  that proof, so follow the steps; a worker's "done" is a claim. Trivial and simple work skips it. Set `"build":"blind"` to
  turn it on, or `"build":"off"` with `"build_reason"` when the user says to skip it.
- Done means every item of the request, checked in the real result. Compare the list before you say so.
- Workers commit on their own branch and report the SHA. They do not push, open a PR, or touch `main`.
- In a personal repo with `.vexjoy-queue.json`, work lands without a PR: `merge-queue.py submit --repo . --ref BRANCH`, then
  `merge-queue.py run --repo .`. The queue is the only writer to `main`. Landing still needs the user's request.
- User limits go in as given: `prompt_presets` takes `strict-scope`, `review-only`, `spike`, `ship`, `local-only`, `deeper`.

**Model choice.** Set `model` from the task type, not `inherit`.

| Task type | Model / effort |
|---|---|
| read-only gathering: locate, lookup, cite lines, excerpts, research fetch, log reading | opus / low |
| code writing and edits, debugging, features, refactors, planning, research synthesis, reviews that decide, decisions, no row fits | opus / medium, then high |
| high-risk: auth, data, security, concurrency, irreversible | opus / medium, then high |
| the user named another model | that model, with `"manual_model_override":true` |

All Claude work runs on Opus 5.6. Opus runs at medium effort by default; use high only as an escalation step. After a failed
check, step up: opus/low → opus/medium → opus/high, then stop and report.
Scripts that call `claude` pass the full model name, because the short one can point to an older model. Details: `references/model-selection.md`.

## Load when needed

| When | Load |
|---|---|
| Antigravity or Google AI | `references/antigravity-execution.md` before the first reply |
| Codex | `references/model-selection.md`: `model_policy` replaces the model table |
| `/prompt` or `--shape` | `references/prompt-compiler.md` |
| Unclear request, triage, or interview | `references/interview-and-triage.md` |
| A staged pipeline or a fan-out | `references/workflow-dispatch.md` |
| Workers that write in one repo | `references/scope-claims.md` |
| New skill, hook, or pipeline | `toolkit`. The ADR gate wants `adr/<component>.md` written first, then `adr-query.py register --adr adr/<component>.md` |
| "What can this toolkit do?" | `python3 "$SDIR/list-capabilities.py" summary`, or `search <words>` |
| A script failed | `references/error-handling.md` |
| You must correct a recorded route | `references/routing-telemetry.md` |
