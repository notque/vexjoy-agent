# ADR consultation: prompts, files, and verdict

## Reviewer prompts

Create `adr/{adr-name}/` first. Dispatch every reviewer in one message so no result leaks into another. If a file is missing afterwards, rerun that reviewer alone.

```text
Review the ADR below through one lens: {lens}.
Read the repository's AGENTS.md first.

ADR:
{full adr content}

Write your review to adr/{adr-name}/reviewer-perspectives-{lens-name}.md:

# {Lens} Review: {adr-name}
## Verdict: [PROCEED | NEEDS_CHANGES | BLOCK]
## Analysis
## Concerns
(each with severity: blocking | important | minor)
## Recommendation
```

| Lens name | Lens |
|---|---|
| `contrarian` | Is this the right problem? Which simpler options were not considered? Which assumptions could be wrong? Does the complexity earn its cost? |
| `user-advocate` | Is this easier or harder to use? What new concepts must users learn? What happens to them when it fails? |
| `meta-process` | Does it create a single point of failure, an indispensable component, or hidden coupling? Does it fit the principles in AGENTS.md? What does it cost to keep in 6 months? |

Complex mode ("complex consultation", "full consultation", a new subsystem, or a major API change) adds two workers: one that loads `~/.claude/skills/review/references/reviewer-system.md`, and one that loads the skill for the ADR's domain.

## Synthesis rules

- Read the reviewer files from disk, not the workers' replies, so a later session can audit the result.
- Look for concerns no single reviewer could see: one concern under two names, or one reviewer's accepted trade-off that is another's blocker. Record these as raised by the orchestrator, with severity from their impact.
- Any `blocking` concern or BLOCK verdict means BLOCKED. Do not argue a blocking concern away: change the ADR, then rerun.
- NEEDS_CHANGES is not a soft PROCEED. Make the changes before PROCEED.
- `important` and `minor` concerns do not block. List them.

## `concerns.md`

```markdown
# Concerns: {adr-name}

## Concern 1: [Title]
- **Raised by**: contrarian | user-advocate | meta-process | orchestrator
- **Severity**: blocking | important | minor
- **Description**: [what is wrong or at risk]
- **Resolution**: UNRESOLVED
```

Later resolutions: `RESOLVED: {how}`, `ACCEPTED: {why}`, `DEFERRED: {to what}`.

## `synthesis.md`

`hooks/pretool-synthesis-gate.py` reads this file. It allows writes only for an explicit PROCEED. BLOCKED, both words, "do not proceed", or the unfilled template all block. Get the hash from `python3 scripts/adr-query.py hash --adr adr/{adr-name}.md`.

```markdown
# Consultation Synthesis: {adr-name}

## ADR Path
adr/{adr-name}.md

## ADR Hash
sha256:{digest}

## Verdict: [PROCEED | BLOCKED]

## Agent Verdicts
| Agent | Verdict |
|-------|---------|
| contrarian | [verdict] |
| user-advocate | [verdict] |
| meta-process | [verdict] |

## Agreement and Disagreement
## Blocking Concerns
## Important Concerns
## Minor Concerns
## Synthesis Rationale
```

Report the verdict first, then the blocking concerns or, for PROCEED, the important ones, then the artifact paths.
