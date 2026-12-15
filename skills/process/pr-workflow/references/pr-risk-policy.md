# PR Risk Classification Policy

Deterministic risk classification for pull requests. Maps changed paths and change size to a risk level (LOW / MEDIUM / HIGH) that drives review lane selection.

## Risk Domains

### HIGH-risk paths (always HIGH regardless of size)

Changes touching infrastructure, safety controls, or install surfaces:

| Path pattern | Rationale |
|---|---|
| `hooks/` | Safety hooks govern tool access and session behavior |
| `.github/` | CI workflows, PR templates, Actions config |
| `install.sh` | First-run installer; broad system side effects |
| `scripts/sync-*` | Post-merge sync to user config; add-only invariant |
| `.claude/settings.json` | Permissions, hook registration, tool allowlists |
| `.claude/settings.local.json` | Local permission overrides |
| `AGENTS.md` (root) | Top-level policy file; governs all agent behavior |
| `CLAUDE.md` (root) | Legacy policy file; still high risk because Claude Code reads it and then skips `AGENTS.md` |
| `CODEOWNERS`, `docs/CODEOWNERS` | Changes who must approve |
| Security domain segments: `security`, `auth`, `authn`, `authz`, `oauth`, `compliance`, `secret(s)`, `credential(s)`, `permission(s)`, `sudoers` | Auth, secrets, and compliance code. Matches a whole path segment or a file stem that starts with the word (`auth.py`, `security-review-scan.py`), never `author` or `workflow-authoring`. Markdown files are exempt: prose about security follows the other rules |

### LOW-risk paths (LOW when no HIGH paths present and size is small)

Changes confined to documentation or registry metadata:

| Path pattern | Rationale |
|---|---|
| `docs/**` | Documentation only |
| `adr/**` | Architecture decision records (local-only) |
| `**/INDEX.json` | Generated registry indices |
| `skills/**/references/*.md` | Reference content (progressive disclosure) |
| `agents/**/references/*.md` | Agent reference content (progressive disclosure) |
| `tests/`, `test/`, `__tests__/`, `testdata/`, `fixtures/`, `test_*.py`, `*_test.py`, `*_test.go`, `*.test.ts`, `*.spec.js` | Test code |
| Comment-only diff in a MEDIUM path | Every added and removed line is blank or a comment; pragma comments (`# noqa`, `# type:`, `//go:`, `// eslint-`) do not count |

HIGH rules run first, so `hooks/tests/` and `skills/security/references/` stay HIGH.

### MEDIUM baseline

Everything else. Large changes recommend a split; MEDIUM paths remain MEDIUM unless a HIGH path is present.

### Blast-radius tier and CODEOWNERS

`blast_tier` is the path-only tier before size escalation: `low`, `standard`
(MEDIUM), or `high`, taken from the highest file. When `.github/CODEOWNERS`,
`CODEOWNERS`, or `docs/CODEOWNERS` exists, a file whose last matching rule
names reviewers stays at `standard` or above, and `codeowners.owned_files` lists
the reviewers to request. A catch-all rule (`*`) does not raise a tier.
CODEOWNERS names who must review, so it sets a floor, not HIGH.

`scripts/right-size-review.py` applies the same tier to the reviewer roster:
`high` raises the file-scope tier to at least 2. `low` caps it at 2 only
for a small change (200 lines or fewer); a larger low-blast change keeps its
tier because size escalation applies. `scope_tier` keeps the unadjusted value.

## Size Classification

Derived from `right-size-review.py` tier data:

| Size tier | Changed lines | Label |
|---|---|---|
| small | 1-200 | Routine change |
| medium | 201-800 | Substantial change |
| large | 801+ | Recommend split |

### Size ceiling

Above 800 changed lines (Tier 3+ territory from right-size-review), emit `recommend_split: true` with rationale. Large PRs increase review burden and merge-conflict risk disproportionately.

## Risk Resolution Rules

1. Any HIGH-risk path present => risk = HIGH (path dominance).
2. All paths LOW-risk AND size small => risk = LOW.
3. All paths LOW-risk AND size medium => risk = MEDIUM (size escalation).
4. All paths LOW-risk AND size large => risk = HIGH (size escalation).
5. Any MEDIUM-risk path AND size small => risk = MEDIUM.
6. Any MEDIUM-risk path AND size medium/large => risk = MEDIUM (size large adds recommend_split).
7. Path-based HIGH always wins; size can escalate but path dominance takes priority.

HIGH paths win. Size escalates documentation-only changes from LOW to MEDIUM or HIGH; other MEDIUM paths stay MEDIUM.

## Review lanes

This reference owns PR review selection. Use the shared procedure in
`../../../review/systematic-code-review/SKILL.md` to execute the review and
verify findings. Other PR phases reuse its result instead of dispatching again.

| Risk | Review lane | Action |
|---|---|---|
| LOW | Direct or single review | Review the diff directly; use one independent reviewer when useful |
| MEDIUM | Full right-size-review roster | Use the tier-appropriate roster from `scripts/right-size-review.py` |
| HIGH | Full roster plus operator sign-off and recovery check | Use the roster, answer every `recovery_prompts` entry in the PR body Notes, and include an operator sign-off note |

A HIGH change is not ready until each `recovery_prompts` entry has a concrete
answer: the revert commit or flag, the disable path for a hook, the
temp-`HOME` installer dry run, or the credential rotation step.

A low tier never waives Review Before Push. On a repo outside your account,
`/pr-review` and `pretool-review-before-push-gate` still apply to every tier.

After a rebase onto a moved base, run
`python3 ~/.claude/scripts/check-rebase-contract-drift.py` before reusing
earlier review evidence. Give each `overlap` the contract-verification pass in
`../../../review/integration-checker/references/rebase-contract-drift.md`.
It is advisory unless the repo opted into `--strict`.

Preserve explicit user or `/do` rosters and protected repository requirements.
A requested comprehensive or three-reviewer review keeps its selected coverage;
a low-risk classification does not cancel it. When a selected roster already
covers the needed domains, do not add a separate parallel-review trio.

Existing authorization remains valid. For HIGH-risk work, record the applicable
operator authorization in Notes; ask only if required sign-off is missing.
Required checks and blocking findings still prevent merge.

When `recommend_split` is true, mention the size and split recommendation. It is
advisory: continue authorized work when the change is coherent. A large deletion
can be easier to review as one unit than several incomplete removals.

Record the reviewed base/head or working diff, covered domains, findings, and
check results. Reuse evidence while its code, dependencies, configuration, and
environment remain relevant. After fixes, recheck changed paths and affected
domains. Repeat the whole roster only when its coverage was invalidated or an
explicit requirement calls for it. CI must cover the head being merged.

## Script Interface

```
python3 scripts/pr-risk-classify.py --base main
python3 scripts/pr-risk-classify.py --base main --head HEAD
```

Output: JSON to stdout, exit 0 always (warn-only gate per PHILOSOPHY.md).

```json
{
  "risk": "medium",
  "size_tier": "small",
  "total_lines": 142,
  "file_count": 8,
  "recommend_split": false,
  "reasons": ["8 files changed across medium-risk paths"],
  "high_risk_files": [],
  "review_lane": "full-roster",
  "blast_tier": "standard",
  "tier_counts": {"low": 2, "standard": 6, "high": 0},
  "codeowners": {"file": null, "owned_files": [], "owned_count": 0},
  "recovery_prompts": [],
  "reason_codes": ["codeowners_absent"]
}
```

Reason codes: `codeowners_present`, `codeowners_absent`, `codeowners_floor`,
`comment_only_demoted`, `blast_high_recovery_prompts`, and `empty_diff`.
`right-size-review.py` adds `blast_high_floor`, `blast_low_cap`,
`blast_low_cap_skipped_size`, `blast_no_paths`, `blast_tier_flag`, and `blast_classifier_unavailable`, and
writes one `blast_adjustment` line to stderr when it changes or holds the
tier. Count those lines and `recovery_prompts` answers per PR to track how
often the tiers move a roster.
