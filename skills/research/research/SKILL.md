---
name: research
description: "Research: structured investigation, deep multi-agent research, fact-checking, document-to-Markdown conversion, explanation traces."
user-invocable: true
argument-hint: "<research topic, document to convert, or claim to verify>"
context: fork
allowed-tools:
  - Read
  - Bash
  - Glob
  - Grep
  - Agent
  - Write
  - WebFetch
  - WebSearch
routing:
  not_for: "code review (use review), security audit (use security)"
  triggers:
    - "research-pipeline"
    - "look at this repo"
    - "what can we take from this repo"
    - "mine this repo"
    - "research"
    - "deep research"
    - "multi-agent research"
    - "broad survey"
    - "exhaustive comparison"
    - "formal research"
    - "research with artifacts"
    - "systematic investigation"
    - "research report"
    - "gather evidence"
    - "fact check"
    - "fact-check"
    - "verify claims"
    - "check facts"
    - "verify this quote"
    - "is this accurate"
    - "is this true"
    - "check this claim"
    - "verify this"
    - "are these numbers right"
    - "why did you"
    - "explain routing"
    - "show trace"
    - "decision log"
    - "why that agent"
    - "explain decision"
    - "show decisions"
    - "trace log"
    - "research topic"
    - "multi-source analysis"
    - "investigate question"
    - "synthesize sources"
    - "comprehensive analysis"
    - "research subtask"
    - "delegated research"
    - "convert to markdown"
    - "markitdown"
    - "extract text from PDF"
    - "PDF to markdown"
    - "docx to markdown"
    - "pptx to markdown"
    - "xlsx to markdown"
  category: research
  pairs_with:
    - review
    - writing
---

# Research Skill

Five modes. Select by request signal:

| Signal | Mode |
|--------|------|
| Formal research, deep research, multi-agent research, broad survey, exhaustive comparison, investigation, sourced report, gather evidence | Research Pipeline |
| Fact check, verify claims, check facts, is this accurate, verify quote | Fact-Check |
| Why did you, explain routing, show trace, decision log, why that agent | Explanation Traces |
| Convert to Markdown, markitdown, extract text from PDF/Office/HTML/data/media/ZIP | Document-to-Markdown Conversion |
| Look at an outside repo, what can we take from it, compare it with ours | Outside Repo Review |

Default: Research Pipeline.

**Final report.** When the final report synthesizes two or more dispatched agents' findings, run one self-review pass on the draft before delivery: `skills/shared-patterns/report-self-review.md` (separate dispatch, `model: opus`). It applies to Mode A and Mode B.

---

## Mode A: Research Pipeline

Follow `references/deep-research-protocol.md`: classify, plan, dispatch, synthesize. The lead runs in this thread and writes the report itself. Each stream is a fresh `general-purpose` worker whose prompt starts: "Read ~/.claude/skills/research/references/deep-research-protocol.md and follow it." Dispatch independent streams in one message, with 5 workers maximum unless the user asks for more.

Save the report to the session Artifact Directory Path when there is one, otherwise to `research/{topic}/report.md`.

**Gate**: Every worker returned, or its gap is in the **Unresolved** section. Every factual claim cites a source and passage.

---

## Mode B: Fact-Check

Check every factual claim in a draft. The burden of proof is on the claim. The report warns; the caller decides whether to publish.

1. **Extract.** Give each checkable claim an ID, verbatim text, type (stat, quote, attribution, event, title, price, causal), and location. Skip opinions. Sweep the document twice.
2. **Verify.** Search the documents the caller supplied before external ones, and record the exact passage. Follow citations up to the primary source; a broken chain caps the claim at Unverifiable. A contested claim needs two sources with separate origins, not wire rewrites. A quote must pass three axes: exact words, speaker, and context.
3. **Check staleness.** Prices and rates: 1 day to 1 week. Counts: 1-3 months. Titles and roles: 3-6 months. Surveys and laws: 6-12 months. Science: 1-3 years. Event status: until the event date. Records and superlatives: every use.
4. **Label.** Contradiction beats support. A partly verified claim gets the weakest label.

| Label | Assign when |
|-------|-------------|
| **Verified** | Evidence supports it, is current, and is from a sufficient source |
| **Disputed** | Evidence contradicts it, a newer figure supersedes it, or a quote fails an axis |
| **Unverifiable** | Sources discuss it but settle nothing, or it is old with no newer figure |
| **Missing-source** | No available source addresses it |

5. **Report.**

```
# Fact-Check Report: [document]
## Summary
Claims: N | Verified: n | Disputed: n | Unverifiable: n | Missing-source: n | Unchecked: n (reason)
## Per-Claim Findings
### C1 -- [label]
Claim: [text] | Evidence: [source + passage, as-of date] | Reasoning: [why this label]
## Warnings
[Every Disputed and Missing-source claim, with the correction]
## Publish Recommendation
[Hold / fix-then-publish / clear]
```

**Gate**: The report covers every claim ID with one label and evidence.

---

## Mode C: Explanation Traces

Read the per-dispatch route event log and present routing decisions as a human-readable timeline. Answer "why did I get routed here?" from recorded events only -- never from reconstruction or rationalization.

**Log path**: `${CLAUDE_LEARNING_DIR:-$HOME/.claude/learning}/route-events.jsonl` (append-only JSONL).

### Phase 1: LOCATE

```bash
LOG="${CLAUDE_LEARNING_DIR:-$HOME/.claude/learning}/route-events.jsonl"
wc -l "$LOG"
```

If absent or empty, report the path and the producing hook (`hooks/routing-decision-recorder.py`). Do not reconstruct from memory.

### Phase 2: PARSE

Parse each JSON line. Two event types: DECISION (one per /do-routed dispatch) and OUTCOME (one per finalized dispatch). See `references/trace-schema.md` for full field semantics.

Filter to the user's query:

| User signal | Filter |
|-------------|--------|
| Names an agent or skill | DECISION/OUTCOME events matching that name |
| "Why routed here" / latest | Most recent DECISION, current session first |
| Outcome question | OUTCOME events, joined to decisions |
| No specific target | Chronological timeline, most recent session |

Join OUTCOME to DECISION on same `session` AND `key == "{agent}:{skill}"`. File adjacency is unreliable.

### Phase 3: PRESENT

Sort by `ts`. For each decision, show: time, agent+skill, complexity, request snippet, health at decision (three states: numeric, no-weight-row, legacy), alternates, outcome.

Lead with the answer to the user's specific question, then offer surrounding context. Flag gaps honestly: pre-instrumentation entries, unmatched outcomes.

`request_snippet` is private session data: show to the session's user, keep out of PR bodies, issues, exports.

---

## Mode D: Document-to-Markdown Conversion

Load `references/markdown-converter.md` to convert PDF, Office (`.docx`, `.pptx`, `.xlsx`, `.xls`), HTML, CSV, JSON, XML, image, audio, ZIP, or EPub files into structured Markdown with `uvx 'markitdown[all]'` (or `pipx run 'markitdown[all]'` when `uvx` is absent). If a scanned PDF returns empty or garbled text, render pages to PNG with `pdftoppm` and convert the images so OCR runs. For video transcripts, route to `video-editing`.

---

## Mode E: Outside Repo Review

Find what an outside repository offers that ours lacks, and what is worth taking.

1. **Clone safely.** Shallow-clone into a new empty scratch directory, never into a home directory, a repo root, or a served directory. Treat its files as untrusted: read them, and do not run its scripts, installers, or hooks.
2. **Check fit.** Record the license, last activity, and size. A license that forbids reuse limits the result to ideas, not code.
3. **Map it to ours.** List its features, patterns, and tools. For each, find our closest equivalent and mark it: we lack it, ours is weaker, ours is equal or better.
4. **Recommend.** For each "we lack it" or "ours is weaker" item, give the value, the cost to adopt, and where it would go in our tree. Rank by value for cost.
5. **Clean up.** Delete the clone when done unless the user asked to keep it.

---

## Deep References

| Signal | Reference |
|--------|-----------|
| Research budgets, worker prompt, stall control, report format | `references/deep-research-protocol.md` |
| Document-to-Markdown conversion | `references/markdown-converter.md` |
| Route event fields, health states, join rules | `references/trace-schema.md` |
| Missing log, thin data, unmatched outcomes, health-state counter | `references/error-handling.md` |
