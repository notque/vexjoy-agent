# Grill-decisions

Generate a focused, context-specific battery of clear-answer decision questions (Noul, Choice, Score) against a risky slice of a plan, spec, design, code artifact, or topic. Questions come from the artifact itself — not from a static checklist — and target the specific risks and gaps you are unsure about.

Treat grill-decisions as a map, not the north star: expect roughly 90% accuracy when questions have clear, observable answers over tight context. Dumping a huge document and asking dozens of questions makes it hard to write the right questions and lowers accuracy, so slice large artifacts by section or concern and spend effort on question quality rather than count.

Formerly `grill-jev`; that name still routes here. The battery goes through the decisions layer: Gemini Decisions first, Jev second. `DECISIONS_PROVIDER` picks (`auto` default, `gemini`, `jev`); in `auto`, a Gemini outage retries once on Jev. Providers, fallback, and how answers differ: `skills/meta/decisions/references/providers.md`.

## When to invoke

- User says "grill this", "validate my plan", "find holes in my spec", "sanity check", "stress test this", "50 questions", "interrogate", "grill-decisions", "grill-jev"
- **When you are genuinely unsure a plan, spec, or design holds**, before execution begins. Not automatically after every plan. When you are sure, make the decision yourself.
- When the user says "does this look right", "approve this", "is this ready", "review my plan"

## How it works

1. **Read and slice the artifact** — read the plan, spec, design, or code, and isolate the specific risky section or concern when the artifact is large.
2. **Generate focused, clear-answer questions** — the LLM executing this skill produces a tight battery (default ~5–12 sharp questions per slice; hard cap 50 for explicit multi-slice or comprehensive runs) tailored to the slice. It writes the JSON battery (`{"questions": {...}}`) to a temporary file; no secondary model call or API key is used. Questions use all structured shapes:
   - Noul with `{true: {what, examples}, false: {what, examples}}` criteria
   - Choice with `{what, not_for, examples}` per option
   - Score with `{summary, signals}` per level
   - Noul with array `compare` instructions when two state paths need comparison
3. **Send to the decisions provider** — evaluate the questions against the slice or artifact as state, Gemini Decisions first, Jev second (on Jev, through Vercel AI Gateway). Too much context is the most common failure: the artifact is resent with every batch, so split the battery by estimated tokens (`jev_limits.request_tokens`), not by question count, keeping each request under the size target in `skills/shared-patterns/jev-production-lessons.md`. When the artifact alone passes the target, send only the slice each question needs instead of the whole artifact. `scripts/grill-decisions.py` does the splitting: it packs batches by tokens, and when a batch fails it halves and retries down to single questions, so one oversized or malformed question costs only its own answer. A question that still fails is listed as UNANSWERED (unknown, never a pass) and the run exits 2. If a tiny probe also fails, the provider is down and the run stops. The script rejects a malformed battery before sending (for example, Score levels must be a list).
4. **Report findings as a map signal** — high-signal answers with suggested actions, weighed alongside tests, code, and user judgment (never as ground truth or an automatic ship verdict).

## Asking good questions

Question quality is what makes the map roughly 90% accurate instead of noisy. Fuzzy questions or bloated context produce weak findings.

**Context inputs that improve questions:**

| Input | Why it matters | Example |
|---|---|---|
| **Audience** | Who executes or approves this? SRE, junior dev, product manager, external team? | SREs need ops-specific questions; product managers need outcome and risk questions |
| **System context** | What does the system actually do? What are its constraints? | Stateful vs. stateless changes need different risk questions |
| **Purpose** | What decision does this artifact support? | Approval gate → binary questions; risky slice review → focused failure checks |
| **Slice and depth** | 5–12 sharp questions on one risky slice, or separate sliced passes? | Keep each call tight; slice big docs instead of padding one giant battery |

Pass context via `--context "audience: SRE, system: stateful payment service, known constraint: cannot have >5min downtime"`.

**Generation rules:**

1. **Clear answers over open-ended probes** — every question must have a crisp, observable answer from the supplied state. If you cannot tell what `true` and `false` mean in two seconds, rewrite or split the question before sending.

2. **Specific over generic** — questions must name specific steps, systems, or claims in the artifact. "Does step 4's migration define a rollback safe to run under live traffic?" beats "does this have rollback?".

3. **Mentions trigger deeper scrutiny, not shallower** — when the artifact mentions a risk, gap, or uncertainty, ask targeted clear-answer questions about the mitigation. Acknowledgment is not mitigation. "This is risky" without a defined mitigation is itself a finding.

4. **Audience weight** — use audience context to focus questions. An SRE needs ops questions. A junior dev needs step-clarity questions. A product manager needs outcome questions.

5. **Small slices over sprawling batteries** — target 5–12 sharp questions per risky slice. For a large plan or multi-service architecture, split into separate sliced runs by section or concern rather than dumping the entire document and generating 20–50 sprawling questions at once. Technical hard cap stays 50 for backwards compatibility.

**Sharpening loop** — if findings feel generic, split, or off-target:
1. Inspect which questions were vague, compound, or starved of evidence (decisions returns probabilities, not prose advice).
2. Slice the artifact smaller, add missing factual constraints via `--context`, and tighten `criteria` so every question has a clear answer.
3. If you are genuinely unsure which of several concrete risk areas to probe next, ask one Choice over those candidate areas, then rerun the focused slice.

## Question categories

Generate questions covering these nine areas, weighted by what the artifact contains:

| Category | What it finds |
|---|---|
| Completeness | missing phases, undefined terms, unstated assumptions |
| Feasibility | resource constraints, timeline, dependencies |
| Risk & failure modes | what happens when each step fails |
| Scope & boundaries | what's in/out, integration surfaces |
| Verification | how do we know it worked, success criteria |
| Consistency | internal contradictions, duplicate effort |
| Reversibility | can we undo this, migration risk |
| Security & safety | auth, data exposure, destructive operations |
| Cost & throughput | calls, tokens, and requests per run and per second against the provider's documented rate limits; fan-out size; concurrency; retry policy; eval cost |

## Visual goals

When the plan or artifact has a visual goal, require a rendered candidate and a reference image in the state instead of a description. If either is missing, that is the first finding. Load `grill-visual-plans.md` for the state, the question set, and the code. Judge screenshots with `scripts/grill-decisions.py --image` (below). Other visual batteries go through `decisions.evaluate_packed` (or `jev_transport.evaluate`, which follows the same provider). API and limits: [images.md](images.md).

## Images and screenshots

`--image [NAME=]PATH` (repeat) and `--images-dir DIR` (png, jpg, jpeg, webp, named by file stem) add images. The script prepares each (resize, encode). Gemini Decisions takes them as labelled image blocks; on Jev they need the direct API, so with `TYPESAFE_API_KEY` set the script forces `JEV_TRANSPORT=direct` and never tries Vercel. With neither a Gemini key nor `TYPESAFE_API_KEY`, the run exits 2 with one line. `--file` and `--text` are optional when images are given.

Grill these screenshots for clarity and misleading panels:

```bash
python3 scripts/grill-decisions.py --images-dir shots/ --questions-file /tmp/grill-questions.json \
  --context "audience: on-call SRE; each image is a Grafana dashboard"
python3 scripts/grill-decisions.py --image home=home.png --image cpu=cpu.png --questions-file /tmp/grill-questions.json
```

Each question picks its images in `--questions-file`. Both forms are optional and combine:

```json
{"questions": {
  "cpu_panel_misleading": {"type": "noul", "report_when": "true", "images": ["cpu"],
    "instructions": {"question": "Does the CPU panel imply load the data does not show?"}},
  "home_vs_cpu_units": {"type": "noul", "report_when": "true",
    "instructions": {"question": "Do {img:home} and {img:cpu} label the same unit differently?"}}
}}
```

- `"images": [names]` sends those images in `state.images` (key = name). The field is removed before the question is sent.
- `{img:name}` in question text references the image inline; each use bills the image again. An unknown name exits 2.
- A question with neither gets every image. If its request would pass about 24,000 tokens, it is not sent: it shows under UNANSWERED (exit 2) with the fix, add `"images"`. Without `--questions-file` and with 2+ images, the fallback battery is sent once per image (ids `id@name`) and the cost is printed on stderr.
- Literal `{img:x}` in `--file`, `--text`, or `--context` is sent as plain text. If a batch fails, earlier answers are still reported and the rest show under UNANSWERED.
- Requests are packed by tokens (`jev_limits.IMAGE_REQUEST_TARGET_TOKENS`); questions with the same image set share requests. Each request carries only the images its questions use, so an image is billed once per request that carries it. Overlapping sets are not merged. Few images per question keeps cost down.
- Ask one defect kind per question (see `images.md`). Pair image judgments with measured numbers.

## Plans that call Jev, Gemini, or another metered API

A plan can be complete, feasible, and safe and still fail in production because one run spends the provider's per-second limit. Grill it on arithmetic, not just on prose:

0. **Check it against the rules.** Load `skills/shared-patterns/jev-production-lessons.md` and turn every unticked pre-ship checklist item into a `cost_` Noul with `report_when: "false"`. Name the exact number in the question: "Does the plan keep every request at or under 4k tokens or a measured reliable size?", "Does it send each stage's requests at once, with an instance cap near floor(0.25 × 250,000 / tokens_per_request)?", "Does it set attempts, per-attempt timeout, run deadline, and a retry budget near 4 × requests × failure rate?"
1. **Price it first.** When the artifact calls Jev, build (or ask for) a JSON of every request one run sends and run `python3 scripts/jev-budget-check.py --payload run.json --concurrency C --concurrent-runs N --attempts A`, plus `--eval-cases N` for any eval the plan runs. A `fail` is a high-signal finding on its own; a `warn` goes in the report. Put the check's summary in state under `budget` so battery questions can inspect it.
2. **Ask about throughput explicitly.** Include Cost & throughput questions (see `grill-question-battery.md`): does the plan state tokens per run and per second against the account's rate limits (250,000 input tokens per second and 1,200 requests per minute on 2026-09-22; the TypeSafe console holds the current numbers)? Does it fan full detail out over every unit, or cascade? Is in-flight concurrency capped? Do retries use jittered exponential backoff with a per-run budget? Is the eval priced and paced? Which errors mean "back off" on the production transport (Vercel AI Gateway reports upstream overload as 503)?
3. **Treat "each request fits" as unproven.** A plan that shows every request under the per-request limit has not shown the run fits. Look for the per-second number.
4. **Diagnoses need measurements.** When the artifact explains a failure (an outage, a size cap, a bad payload), ask whether it measured the run's own rate and retry count and tested a small known-good request on the same transport before concluding.

## Alt-model fallback and second opinion: not used here

`scripts/grill-decisions.py` calls `jev_transport.evaluate`, which follows the
decisions provider (Gemini first, Jev second, with the auto-mode Jev retry on
a Gemini outage). When a tiny probe also fails, the provider is down and the
run stops (see "How it works," step 3). It does not call
`evaluate_with_fallback` or `evaluate_second_opinion` (`decisions`, "Fallback
and second-opinion modes") — a 50-question interrogation battery answered by
the alt model is a different, unvalidated review quality, not a drop-in
substitute. If a caller wants a second or different opinion on one specific
finding from a grill-decisions run, ask it as its own Noul/Choice/Score question
through `decisions.second_opinion` (Gemini and Jev side by side) or
`evaluate_second_opinion` directly, and report each answer labeled and
separate, never folded into the grill-decisions findings list.

## Plans that use decision-model judgments

A plan whose steps call Jev or Gemini can fail on the questions rather than the volume. Grill it on the model's known edges (`skills/meta/decisions/references/question-design.md`, Known model edges), as Noul or Choice questions with named evidence:

- Does any decision question ask for counting, arithmetic, date order, or a magnitude read from a `score`? Code should.
- Is any question a compound of several judgments, or a "which one" asked as a Noul per candidate? Split it, or use a Choice with `none`.
- Does a Choice lean on option order, with no reversed-order check for a high-stakes pick?
- Does the plan pin a versioned model ID (this toolkit pins `jev-1.14.0`), or does it use `jev-latest`, which moves between versions? A threshold tuned on one version needs a rerun on the next.
- Does it gate on `confidence` for every answer, where taking the best option would do? Does it treat a Noul near 0.5 as "medium"?
- Does it put untrusted text in state with no criteria naming what counts as evidence?
- Does it depend on images, Box, or long context, which TypeSafe labels non-production, as the only gate?

## Question generation prompt

Use this system prompt to generate the question battery:

```
You are generating a focused decision question battery (Jev question shape) to interrogate a slice of an artifact.
The artifact slice is provided as state at key "artifact".

Decisions is a map, roughly 90% accurate when questions have clear, observable answers over tight context.
Generating many sprawling questions over a large artifact lowers question quality and accuracy.

Target 5 to 12 sharp, clear-answer questions for the specific risky slice (hard cap: 50 only for
explicit multi-slice runs). For a large plan or multi-service design, slice by section or concern
and grill each slice separately instead of dumping everything at once.

For each question, choose the most appropriate primitive:
- Noul: yes/no probability. Use when the answer is clearly observable as true or false. Always add
  structured criteria (true/false with what + examples) when the boundary is non-obvious, plus
  report_when ("true" or "false").
- Choice: pick one from a known set. Use for risk levels, categories, reversibility classifications,
  plus report_choices listing only concerning options.
- Score: position on a spectrum. Use for completeness, timeline realism, detection speed.

Use array compare instructions when two or more fields in the state
need to be compared side by side. Score levels are situations, 2 to 10 of them;
phrase every Noul so a high value means yes; ask "which one" as a Choice.

Focus questions on the actual claims and risks in the supplied slice. Skip any category that has no
trigger in this slice. Output a JSON object: {"questions": {"question_id": <question_def>, ...}}.
```

## Running the battery

```bash
# File artifact
python3 scripts/grill-decisions.py --file task_plan.md --mode plan

# Inline text
python3 scripts/grill-decisions.py --text "$(cat task_plan.md)" --mode plan

# The executing LLM writes /tmp/grill-questions.json, then the decisions provider evaluates it.
python3 scripts/grill-decisions.py --file design.md --questions-file /tmp/grill-questions.json
```

The executing LLM owns question generation; the script only evaluates a supplied battery through the decisions provider. Without `--questions-file`, it uses the static fallback battery. The compact guide in `grill-question-battery.md` provides:
- Example shapes for the LLM question generator
- Fallback when generation is unavailable
- Test fixture for unit tests

## Output

```
GRILL-DECISIONS FINDINGS — mode: plan — 9 questions (questions file)
============================================================
HIGH SIGNAL (2 findings):
  [completeness/c_has_success_criteria] noul=0.11 FALSE
    → address: does the plan define measurable success criteria
  [risk/r_migration_live_safety] noul=0.84 TRUE
    → address: does step 4's migration run against live traffic without a rollback

CATEGORY SUMMARY:
  completeness  1 finding   risk  1 finding

MAP SIGNAL (completeness): 1.4/3 — Partially complete; map suggests gaps to review (not ground truth)
```

## Primitive shapes — quick reference

```python
# Noul with structured criteria
"has_success_criteria": {
    "type": "noul",
    "instructions": {"question": "Does the plan define measurable success criteria?",
                     "inspect": "artifact"},
    "criteria": {
        "true":  {"what": "Specific, observable outcomes are named",
                  "examples": ["all tests pass", "p95 latency < 200ms"]},
        "false": {"what": "Success is vague or absent",
                  "examples": ["it works", "done"]}
    }
}

# Choice with what/not_for/examples
"overall_risk": {
    "type": "choice",
    "instructions": {"question": "What is the overall risk level?",
                     "focus": "Weigh irreversibility, dependency count, blast radius."},
    "criteria": {
        "low":  {"what": "Reversible, few dependencies, limited blast radius",
                 "not_for": "Any step that cannot be undone",
                 "examples": ["adding an optional config flag"]},
        "medium": {"what": "Some irreversibility or cross-system dependencies",
                   "examples": ["schema migration with rollback plan"]},
        "high": {"what": "Irreversible steps, wide blast radius",
                 "examples": ["deleting a table", "replacing auth system"]}
    }
}

# Score with summary/signals levels
"completeness": {
    "type": "score",
    "instructions": {"question": "How complete is this plan?",
                     "note": "Judge whether a competent engineer could execute it without guessing."},
    "criteria": [
        {"summary": "Critically incomplete",
         "signals": ["missing phases", "undefined terms", "no rollback"]},
        {"summary": "Partially complete",
         "signals": ["main path clear", "some steps vague"]},
        {"summary": "Mostly complete",
         "signals": ["all phases named", "minor details missing"]},
        {"summary": "Complete",
         "signals": ["all steps actionable", "success criteria defined"]}
    ]
}

# Noul with array compare instructions
"assumption_vs_reality": {
    "type": "noul",
    "instructions": {
        "question": "Do the plan's assumptions conflict with the known system context?",
        "compare": ["artifact", "context"],
        "focus": "Look for things the plan takes for granted that could be false."
    }
}
```

Question-authoring guide: `grill-question-battery.md`. Visual goals: `grill-visual-plans.md`.

## Integration into planning workflows

A skill or agent that produces a plan calls grill-decisions when the user asks for it or when it is genuinely unsure the plan holds. When it is sure, it decides and says why:

```python
import subprocess

result = subprocess.run(
    ["python3", "scripts/grill-decisions.py", "--file", plan_path, "--mode", "plan", "--questions-file", questions_path],
    capture_output=True, text=True
)
print(result.stdout)
# Non-zero exit when HIGH SIGNAL findings exceed threshold
```
