# Question Battery Guide

Use this guide to author a focused, context-specific JSON battery for the decisions grill (`grill.md`).
The LLM executing the skill writes the battery; `scripts/grill-decisions.py` only
validates and evaluates it through the decisions layer (Gemini Decisions first,
Jev second). Do not call another model to write the battery or require
an extra API key.

## Coverage and slicing

Decisions is a roughly 90% map when asked clear-answer questions over tight context.
Dumping a large artifact and asking 20–50 sprawling questions lowers question quality
and accuracy. Target **5–12 sharp, clear-answer questions per risky slice**. For a
large plan or design, split by section or concern (for example, migration safety vs.
auth boundaries) and run one focused battery per slice. The technical hard cap stays
50 for explicit multi-slice runs.

Cover only the risk areas that actually apply to the slice:

| Area | Investigate |
|---|---|
| Completeness | Success criteria, ownership, dependencies, scope, terminology, exit conditions |
| Feasibility | Timeline, capacity, unknowns, prerequisites, test environment, single points of failure |
| Risk | Data loss, irreversible work, failure propagation, external dependencies, observability |
| Boundaries | Interfaces, shared state, backwards compatibility, parallel work, change isolation |
| Verification | Acceptance criteria, smoke and regression tests, baselines, alerting, recovery evidence |
| Consistency | Contradictions, duplicate work, naming, conventions, assumptions, documentation |
| Reversibility | Rollback, migration, cleanup, rollback testing, audit trail |
| Security | Credentials, authorization, input validation, destructive actions, rate limits, logs |
| Decisions usage | Counting or dates asked of decisions, compound questions, Noul-per-candidate where a Choice fits, option-order bias, unpinned `jev-latest`, confidence gates on every answer, image-only gates |
| Cost & throughput | Calls, tokens, and requests per run and per second vs documented limits; fan-out; concurrency cap; retry backoff and budget; eval cost; production transport |

## Battery Format

The file must be a JSON object matching `{"questions": {"<id>": {...}}}` (the schema
`scripts/grill-decisions.py` validates). Every question needs `type` (`"noul"`, `"choice"`,
or `"score"`), `instructions`, and finding polarity (`report_when` on Noul; `report_choices`
on Choice). Prefix IDs by category (`c_`, `f_`, `r_`, `s_`, `v_`, `k_`, `rev_`, `sec_`, `cost_`).

```json
{
  "questions": {
    "c_success_criteria": {
      "type": "noul",
      "report_when": "false",
      "instructions": {
        "question": "Does the rollout define observable success criteria for each changed service?",
        "inspect": "artifact",
        "focus": "Named metrics, thresholds, and the person who decides whether to proceed."
      },
      "criteria": {
        "true": {
          "what": "Every service has a measurable success signal and a named decision-maker.",
          "examples": ["p95 latency stays below 200 ms", "on-call approves the next phase"]
        },
        "false": {
          "what": "Success is subjective, implied, or lacks an accountable person.",
          "examples": ["monitor it", "should work normally"]
        }
      }
    },
    "rev_rollback_readiness": {
      "type": "score",
      "instructions": {
        "question": "How ready is the data migration for rollback after live writes begin?",
        "inspect": "artifact",
        "focus": "Ordering, compatibility window, backups, and irreversible transforms."
      },
      "criteria": [
        {"summary": "Unsafe", "signals": ["no rollback", "irreversible transform"]},
        {"summary": "Partial", "signals": ["rollback exists but live writes are not addressed"]},
        {"summary": "Ready", "signals": ["tested rollback and explicit compatibility window"]}
      ]
    },
    "r_deployment_fit": {
      "type": "choice",
      "report_choices": ["mismatch"],
      "instructions": {
        "question": "Which deployment pattern does this plan actually use relative to its stated availability constraint?",
        "inspect": "artifact"
      },
      "criteria": {
        "phased_fit": {
          "what": "Progressive rollout with measured gates that satisfies the availability constraint.",
          "not_for": "Changes that cannot safely run in mixed-version mode.",
          "examples": ["canary", "region-by-region"]
        },
        "atomic_fit": {
          "what": "One coordinated switch with a prepared rollback that fits the downtime budget.",
          "not_for": "Systems that require zero-downtime migration windows.",
          "examples": ["feature-flag cutover"]
        },
        "mismatch": {
          "what": "Rollout approach conflicts with the stated availability or compatibility constraint.",
          "examples": ["breaking schema drop during zero-downtime window"]
        }
      }
    }
  }
}
```

## Prompting Pattern

Ground every question in a specific claim, component, step, or omission in the
slice, and phrase it so the answer is clearly observable (yes/no Noul, bounded
Choice, or situation-based Score). Acknowledge risks only when the plan also
defines the mitigation.

| Weak | Strong |
|---|---|
| Does this have rollback? | Does step 4's schema change define a rollback safe after the dual-write phase begins? |
| Is testing sufficient? | Does the plan name an acceptance test proving the new authorization check rejects cross-tenant reads? |
| Are dependencies known? | Does the plan name the vendor quota and a person responsible for obtaining the required increase before launch? |

## Shape Selection

Use the smallest structured form that makes the answer crisp and actionable:

- **Noul (`report_when`):** presence or absence of an observable property or risk.
- **Score (list of `{summary, signals}` levels):** maturity, risk, operational readiness, or evidence strength.
- **Choice (`report_choices`):** mutually exclusive categories with `what`, `not_for`, and `examples`.
- **Compare (`instructions.compare`):** two explicitly named state paths, such as pre- and post-migration authorization behavior.

```json
{
  "questions": {
    "sec_tenant_isolation_preserved": {
      "type": "noul",
      "report_when": "false",
      "instructions": {
        "question": "Does the replacement cache key in `after` preserve the tenant identifier present in `before`?",
        "compare": ["before", "after"],
        "focus": "Tenant identifier present in every cache key."
      }
    }
  }
}
```

## Clear-Answer Question Bank

Decisions primitives return probabilities over closed answers, not open-ended prose.
Select and specialize only the few items that apply to your slice, substituting the
artifact's exact steps, components, and constraints.

### Completeness

- **Noul (`report_when: "false"`):** Does every stated phase define an observable completion check (metric, exit code, or artifact)?
- **Noul (`report_when: "true"`):** Does the slice rely on a term, interface, dependency, or credential that is never defined or assigned to anyone?
- **Noul (`report_when: "false"`):** Does the slice state what is explicitly out of scope?
- **Score:** How complete is this slice for an engineer executing it without guessing (missing phases → partially complete → mostly complete → actionable)?

### Feasibility

- **Noul (`report_when: "true"`):** Does any step depend on an unverified external quota, permission, or scarce environment with no fallback?
- **Noul (`report_when: "false"`):** Does the test environment reproduce the production constraint this slice relies on?
- **Noul (`report_when: "true"`):** Does the slice contain an unstated single point of failure during rollout?
- **Score:** How realistic is the timeline or sequencing given the stated dependencies (unrealistic → optimistic → realistic → conservative)?

### Risk and Safety

- **Noul (`report_when: "true"`):** Can the changed path lose, duplicate, leak, or corrupt persistent data?
- **Choice (`report_choices: ["broad", "critical"]`):** What is the blast radius if this slice fails (`isolated` / `limited` / `broad` / `critical`)?
- **Noul (`report_when: "false"`):** Does the slice define monitoring or alerting that detects failure before users report it?
- **Noul (`report_when: "true"`):** Could credentials, personal data, or privileged tokens appear in logs or error responses?

### Scope and Interfaces

- **Noul (`report_when: "true"`):** Does the slice change an existing API, job, or schema contract without stating consumer compatibility or migration steps?
- **Noul (`report_when: "true"`):** Does shared mutable state make concurrent rollout or retries unsafe?
- **Noul (`report_when: "false"`):** Does the slice specify behavior under retries, partial failure, or stale clients?

### Verification and Recovery

- **Noul (`report_when: "false"`):** Does the slice name an acceptance test that verifies the user-visible outcome rather than only internal details?
- **Noul (`report_when: "false"`):** Does the slice record a pre-change baseline for before/after comparison?
- **Noul (`report_when: "false"`):** Does the slice define an exact stop/rollback trigger and who verifies recovery?

### Cost and Throughput

Ask these only when the slice calls decisions, an LLM, or another metered API. Put
`jev-budget-check.py` output in state as `budget` when it exists.

- **Noul (`report_when: "false"`):** Does the plan state tokens per run and peak tokens per second against the provider's documented rate limits (not only the per-request limit)?
- **Noul (`report_when: "true"`):** Does one run fan the full question set out over every unit where a cheap wide stage followed by detail for a shortlist fits?
- **Noul (`report_when: "false"`):** Does the plan cap in-flight concurrency across concurrent runs and use jittered exponential backoff with a per-run retry budget?
- **Noul (`report_when: "false"`):** Does the plan separate retryable transport errors (for Jev via Vercel AI Gateway: 429, 503, 529) from stop errors (401, 402, 422)?
- **Noul (`report_when: "false"`):** Are eval or benchmark runs priced and paced so they cannot trip limits a live app shares?
- **Noul (`report_when: "false"`):** Were latency, failure rate, and request size measured on the production transport?

Example Noul with structured criteria:

```json
{
  "questions": {
    "cost_priced_per_second": {
      "type": "noul",
      "report_when": "false",
      "instructions": {
        "question": "Does the plan price one run in tokens per second and requests per minute against the provider's documented rate limits, counting retries and concurrent users?",
        "inspect": "artifact"
      },
      "criteria": {
        "true": {
          "what": "Per-second and per-minute numbers are stated and compared with documented limits",
          "examples": ["~45k tokens/run, peak ~40k tokens/s at 3 users, under 25% of 250k"]
        },
        "false": {
          "what": "Only per-request fit, or no numbers",
          "examples": ["each batch stays under 64k tokens", "requests run in parallel for speed"]
        }
      }
    }
  }
}
```

### Consistency and Reversibility

- **Noul (`report_when: "true"`):** Do any statements, dates, or constraints inside the slice contradict one another?
- **Noul (`report_when: "true"`):** Does the slice duplicate an existing capability, policy, or source of truth without retiring it?
- **Choice (`report_choices: ["partially_reversible", "irreversible"]`):** Can persistent state return to its prior valid form after deployment (`fully_reversible` / `mostly_reversible` / `partially_reversible` / `irreversible`)?
- **Noul (`report_when: "false"`):** Has rollback been verified or planned under conditions close to the proposed release?

## Final Review

Before writing the JSON file, verify that the battery:

1. Uses valid `{"questions": {"<id>": {...}}}` structure with `report_when` on Nouls and `report_choices` on Choices.
2. Keeps every question clear-answer and observable from minimal supplied state (no open-ended prose questions).
3. Names slice-specific steps, components, or constraints in most questions.
4. Eliminates duplicate questions phrased differently.
5. Targets 5–12 sharp questions per slice (splitting large artifacts by concern instead of padding volume; hard cap 50).
6. Includes Cost and Throughput questions when the slice calls a metered API.
