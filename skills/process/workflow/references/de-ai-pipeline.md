---
description: "Scan-fix-verify loop for removing AI writing patterns from docs."
user-invocable: false
argument-hint: "[<path-or-glob>]"
allowed-tools:
  - Read
  - Write
  - Edit
  - Bash
  - Grep
  - Glob
  - Agent
routing:
  force_route: true
  triggers:
    - de-ai docs
    - clean ai patterns
    - fix ai writing
    - scan and fix docs
    - remove ai tells
    - de-ai pipeline
  pairs_with:
    - writing
  complexity: Medium
  category: content
---

# De-AI Pipeline

Remove AI writing patterns from documentation: scan, fix, and scan again, at most 3 iterations. `scripts/scan-ai-patterns.py` detects them against `scripts/data/banned-patterns.json`. Never call a file clean without running the scanner.

`references/de-ai-pipeline.js` is the native workflow form of this loop.

### Phase 1: SCAN

```bash
python3 ~/.claude/scripts/scan-ai-patterns.py --errors-only --json [files]
```

With no files it scans all docs. Group hits by file. Mark a hit as a false positive when it is a technical term, a skill or command name, or a schema value. **Gate:** zero errors means report CLEAN and stop.

### Phase 2: FIX

Rephrase each sentence that has a hit. Never drop a fact to avoid a match: if a clean rephrase does not exist, skip the hit and report it. Leave code blocks, inline code, frontmatter, and blockquotes unchanged; a hit inside one is a false positive. With two or more files, dispatch one worker per file with the path and its hits.

### Phase 3: VERIFY

Run the scanner again on the same files. If errors remain, return to Phase 2 until iteration 3, then report what is left.

### Phase 4: REPORT

```
DE-AI PIPELINE: [CLEAN | PARTIAL | FAILED]
  Iterations: N/3
  Files scanned: N
  Files fixed: N
  Errors found: N (initial) -> N (final)
  False positives: N (list each one, to refine the patterns)
```

Stage the fixed files by name. Do not commit.
