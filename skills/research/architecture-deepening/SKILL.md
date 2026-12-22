---
name: architecture-deepening
version: "1.2.0"
description: "Improve architecture across modules by deepening interfaces."
user-invocable: true
command: architecture-deepening
allowed-tools:
  - Agent
  - Bash
  - Read
  - Write
  - Edit
  - Glob
  - Grep
routing:
  triggers:
    - improve architecture
    - improve codebase architecture
    - improve the codebase architecture
    - find architecture improvements
    - deepen architecture
    - find shallow modules
    - architecture improvement
    - module depth analysis
    - deepening opportunities
    - improve module interfaces
    - architecture deepening
  not_for: "local cleanup/refactoring (use workflow), feature design (use workflow), architecture overview/explanation (use assessment), or vague complexity reduction; requires cross-module interface or caller-burden evidence"
  pairs_with:
    - review
    - assessment
  complexity: Medium
  category: analysis
---

# Architecture Deepening

Find modules whose interface is too close to their implementation, and design interfaces that hide more. Defects and style belong to the `review` skill.

Terms: **depth** is the functionality a module gives for the interface a caller must learn. A **seam** is a boundary where a module could absorb more: a *data* seam (callers build or unpack the same shape), a *protocol* seam (callers make the same calls in the same order), or a *temporal* seam (callers must know when something is ready or stale). The **deletion test** asks which caller code disappears when the interface changes. If the answer is "none", the change only moves code.

Survey and design keep source code read-only. Write and Edit apply only to decision records the user approved. The `workflow` skill makes code changes.

### Phase 1: EXPLORE

Read `references/maintenance-lifecycle.md`: it holds the entry rules, evidence floor, candidate schema, and handoff contract.

1. **Choose the scope.** Use the directory or package the user named. Otherwise use the review, overview, feature, or fixed bug that triggered the run. With neither, rank the module paths changed in the last 50 commits and inspect the top few. Recent change raises priority; it is not proof of shallowness. Widen once, only when the scope has no usable evidence and the request covers the whole repository.
2. **Read prior architecture decisions.** Suppress a matching stable rejection unless its recorded assumptions changed.
3. **Find shallow modules.** Look for callers that must read the source, set up internal state, handle errors that expose internals, or coordinate several modules for one operation. For each, cite the interface, caller burden, affected callers, change evidence, and prior-decision match. Score it HIGH, MEDIUM, or LOW by leverage, and name the seam for each HIGH.

**Gate**: Emit either ranked candidates that meet the evidence floor, or the no-findings record with its terminal typed handoff. Validate no-findings inline with `scripts/handoff.py validate --stdin`; it creates no file. Both results pass. Never pad the candidate count.

### Phase 2: PRESENT CANDIDATES

Show at most 5:

| Rank | Module | Depth Score | Evidence | Seam | Leverage | Prior Decision |
|------|--------|-------------|----------|------|----------|----------------|

Ask which candidate to explore, reject, or defer, and stop until the user chooses. A rejection or deferral closes with a terminal handoff. Persist it only when the durability test passes and the user approves the write.

For the chosen candidate, design 2-3 interfaces. For each, give the signature, what callers no longer need to know, the deletion-test result, and what flexibility is lost.

**Gate**: The chosen candidate has at least 2 alternatives with deletion-test results, or the run closed as rejected or deferred.

### Phase 3: DESIGN CONVERSATION

Challenge each alternative with the user: escape hatches, incremental migration, how to test it through the new interface, and whether it creates shallowness elsewhere. Use at most 3 rounds. Then ask whether to select, defer, or close as no-change. This lifecycle has no prototype state: defer, and start a prototype as a separately approved workflow.

Record the decision:

```markdown
## Deepening Decision: {module name}

**Current interface**: {what callers see today}
**Proposed interface**: {what callers would see after}
**What moves behind the interface**: {details callers no longer manage}
**Deletion test**: {what caller code can be removed}
**Migration path**: {incremental adoption plan}
**Trade-offs accepted**: {flexibility traded for simplicity}
**Next skill**: {workflow | null}
**Next pipeline**: {systematic-refactoring | null}
```

Read `references/maintenance-lifecycle.md` and emit its typed `Architecture Change Handoff`. Emission means returning the complete JSON contract even when execution is read-only; persistence is a separate authorized action. Include `"origin": "architecture-deepening"`. A rejected input is not a terminal architecture result: emit no handoff, authorize no path, and dispatch no successor when fingerprint, containment, symlink, or provenance validation fails. For action-bearing results when writes are authorized, pipe that same JSON to `scripts/handoff.py write --stdin`; this neutral boundary validates the schema, decoded candidate module, paths, successor, and ADR provenance before its repository-anchored atomic writer makes the first write under `adr/handoffs/`. Validate no-findings with `scripts/handoff.py validate --stdin` and keep it inline. Classify bounded behavior-preserving work with `next_skill: workflow` and `next_pipeline: systematic-refactoring`; classify public or cross-module interface migration and new behavior with `next_skill: workflow` and a null pipeline; close no-change results with both fields null. Every selected handoff contains non-empty repository-relative module and caller paths, current/proposed interface, migration, and measurable criteria for the `testing` skill's Verification mode.

For a MEDIUM/HIGH behavior-preserving refactor or HIGH-risk no-change result, create one canonical ADR through `scripts/repository_artifact.py write`, register it, capture its hash, run `adr-query.py validate-registration`, and consult it before terminal dispatch. For interface migration or new behavior, leave consultation fields null and dispatch the handoff to feature DESIGN. Feature DESIGN adopts it, creates/registers the canonical feature ADR, and the pre-IMPLEMENT consultation gate consults every architecture-origin feature once, including Simple work.

When the durability test passes and the user approves persistence, create a schema-valid JSON decision record and use only `decision_memory.py append`. The command records shared/local scope, locks, re-reads, and atomically fsyncs the update. Offer `docs/architecture-decisions.md` for shared memory or `.local/architecture-decisions.md` for discoverable ignored memory. Do not edit either store directly.

**Gate**: The decision and typed handoff contain every required field, and the user approved the next workflow before dispatch.

## References

- [Maintenance Lifecycle](references/maintenance-lifecycle.md)
- [Handoff Schema](../../shared-patterns/schemas/architecture-change-handoff.schema.json)
- [Decision-Memory Record Schema](references/decision-memory-record.schema.json)
