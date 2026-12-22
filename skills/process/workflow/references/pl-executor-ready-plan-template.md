# Executor-ready plan template

For plans run by the `process` skill's Subagent mode. The executor starts with
no memory of the planning session, so excerpts, paths, verify commands, and stop
conditions go inline. For audit-driven plans use the `improve` skill's
`plan-template.md` instead.

This skeleton replaces the one in `pl-plan-files.md`; keep that file's Status
line so the plan can be resumed.

## Plan Structure

Every executor-ready plan follows this skeleton. Sections marked **(required)** cause executor failure when absent.

````markdown
# Plan: [Title]

## Metadata (required)
- **Created**: YYYY-MM-DD
- **Base SHA**: [output of `git rev-parse --short HEAD` at plan creation time]
- **Branch**: [branch name]
- **Author**: [who created the plan]

## Goal (required)
[One sentence: the end state this plan produces.]

## Scope (required)

### In-scope files
[Exhaustive list of files this plan creates or modifies. One per line.]
- `path/to/file-a.go`
- `path/to/file-b.go`

### Out-of-scope files
[Files the executor must leave untouched. Touching these triggers a STOP.]
- `path/to/unrelated.go`
- `config/production.yaml`

## Steps (required)

### Step 1: [Title]

**What**: [Concrete description of the change.]

**Context** (inlined):
```[language]
// Current state of the code being changed.
// Paste the relevant excerpt here — 10-30 lines, enough to act on.
// The executor reads this, not the file.
```

**Do**:
1. [Specific instruction]
2. [Specific instruction]

**Verify**:
```bash
[command that confirms this step succeeded]
```
**Expected output**: [exact string, pattern, or exit code]

---

### Step N: [Title]
[Same structure as Step 1]

## STOP Conditions (required)

Executor must STOP and escalate (report status, request human decision) when
any of these triggers fire:

1. **Drift detected**: the Base SHA in Metadata is no longer an ancestor of
   HEAD (`git merge-base --is-ancestor <base-sha> HEAD` fails), or a step's
   Context excerpt no longer matches the current file content. Commits made by
   the plan's own earlier steps move HEAD forward and are NOT drift; a rebase,
   reset, branch switch, or edited excerpt means the plan's assumptions may be
   stale.
2. **Verification fails twice**: A step's verify command fails, the executor
   retries once, and it fails again. Two failures signal a plan defect, not a
   transient error.
3. **Out-of-scope touch required**: Completing a step requires modifying a file
   listed in "Out-of-scope files." The plan's boundary was drawn wrong; a human
   must decide whether to expand scope.
4. **Ambiguous or missing instruction**: A step's "Do" section is unclear
   enough that two reasonable interpretations exist, or a section marked
   (required) is absent from the plan. Guessing risks rework.
5. **Test regression**: A previously passing test fails after a step. The change
   broke something outside the step's intent.

## Completion Criteria (required)
[How to verify the entire plan succeeded — final command + expected output.]
````

---

## Drift Check Protocol

**Plan author** stamps the SHA at plan creation:
```bash
git rev-parse --short HEAD
```

**Executor** verifies before starting each dispatch:
```bash
if ! git merge-base --is-ancestor <base-sha> HEAD; then
  echo "DRIFT DETECTED: base <base-sha> is not an ancestor of HEAD"
  echo "STOP: plan assumptions may be stale"
  exit 1
fi
```

This is an ancestry test, not an equality test: each task commits and moves HEAD
forward. Before editing a file, the executor also confirms that the step's
Context excerpt still matches it. A mismatch is drift even when ancestry holds.
On drift, stop and report; the planner updates the plan or confirms it applies.

---

## Rules

- A verify command needs no human judgment, and its expected output separates
  pass from fail. For a refactor with no behavior change, use `git diff --stat`
  and the expected file list.
- Mark each excerpt's source: `// from auth/token.go:45-60 at base SHA abc1234`.
  When a whole file over 100 lines matters, write "read this file in full first".
- A file missing from the in-scope list is out of bounds, even when it is also
  missing from the out-of-scope list.
- The plan's Base SHA is not the `BASE_SHA` that Subagent mode captures when
  execution starts. The first detects drift; the second anchors the final diff.
- On any STOP, the executor reports what it finished, what stopped it, and the
  decision it needs, then waits.
