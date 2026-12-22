# Question Battery Guide

Use this guide to author a focused, context-specific JSON battery for the decisions grill (`grill.md`).
The LLM executing the skill writes the battery; `scripts/grill-decisions.py` only
validates and evaluates it through the decisions layer (Gemini Decisions first,
Jev second). Do not call another model to write the battery or require
an extra API key.

## Coverage and slicing

Write 5-12 clear-answer questions per risky slice. Split a large plan by concern and run one battery per slice. The hard cap is 50.
Cover only the areas that apply:

| Area | Investigate |
|---|---|
| Plan risks | Completeness, feasibility, risk, boundaries, verification, consistency, reversibility, security |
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

## Wording

Name the exact step, component, or omission. "Does this have rollback?" is weak; "Does step 4's schema change define a rollback that is
safe after the dual-write phase begins?" is strong. Acknowledge a risk only when the plan also defines the mitigation.

## Shape Selection

Use the smallest structured form that makes the answer crisp and actionable:

- **Noul (`report_when`):** presence or absence of an observable property or risk.
- **Score (list of `{summary, signals}` levels):** maturity, risk, operational readiness, or evidence strength.
- **Choice (`report_choices`):** mutually exclusive categories with `what`, `not_for`, and `examples`.
- **Compare (`instructions.compare`):** two explicitly named state paths, such as pre- and post-migration authorization behavior.

## Cost and throughput questions

Ask these only when the slice calls decisions, an LLM, or another metered API. Put
`jev-budget-check.py` output in state as `budget` when it exists.

- **Noul (`report_when: "false"`):** Does the plan state tokens per run and peak tokens per second against the provider's documented rate limits (not only the per-request limit)?
- **Noul (`report_when: "true"`):** Does one run fan the full question set out over every unit where a cheap wide stage followed by detail for a shortlist fits?
- **Noul (`report_when: "false"`):** Does the plan cap in-flight concurrency across concurrent runs and use jittered exponential backoff with a per-run retry budget?
- **Noul (`report_when: "false"`):** Does the plan separate retryable transport errors (for Jev via Vercel AI Gateway: 429, 503, 529) from stop errors (401, 402, 422)?
- **Noul (`report_when: "false"`):** Are eval or benchmark runs priced and paced so they cannot trip limits a live app shares?
- **Noul (`report_when: "false"`):** Were latency, failure rate, and request size measured on the production transport?
