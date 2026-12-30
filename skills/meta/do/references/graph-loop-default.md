# Default execution model: loops, graphs, and builder nodes

All non-trivial work runs as a graph of bounded loops rather than a one-shot
prompt. Each layer builds on the previous one:

| Stage | Unit | Default role |
|---|---|---|
| Prompt | Single request | Input specification (`request_verbatim` and acceptance criteria) |
| Agent | Worker with skill and references | Executor inside one graph node |
| Loop | Bounded execute-verify-fix cycle | Node that retries until its check passes or its budget ends |
| Graph | Nodes, edges, barriers, and loop-backs | Control plane connecting loops, fan-out, and verification |
| Builder node | Capability-scaffolding node (`toolkit`) | Runs on a `gap` signal to create or extend a skill, reference, or workflow behind a verification gate |

## When to use each depth

| Request class | Default path |
|---|---|
| Pure Q&A or single-file Trivial edit | Direct single-turn response (no `.graph/` state needed) |
| Simple+ task with clear done-criteria | Default 3-node loop: `execute -> verify` (loops back on `fail`), `builder` on `gap` |
| Multi-step, multi-domain, or Complex task | Explicit multi-node graph with parallel fan-out barriers, verification nodes, and bounded loop-backs |
| Missing skill, recurring failure, or novel workflow | Emit `gap` so the graph escalates to a `builder` node (`toolkit`) |

## Deterministic runner

Use `scripts/graph-loop.py` to manage state, retry bounds, barrier checks,
capability-gap escalation, and telemetry (`events.jsonl`):

```bash
python3 scripts/graph-loop.py scaffold-default --goal "<goal>" --skill "<skill>" --verify-cmd "<cmd>" --out .graph/plan.json
python3 scripts/graph-loop.py validate .graph/plan.json
python3 scripts/graph-loop.py init .graph/plan.json --state-dir .graph
python3 scripts/graph-loop.py status .graph/<run-id>/state.json
python3 scripts/graph-loop.py run-check .graph/<run-id>/state.json --node verify
python3 scripts/graph-loop.py advance .graph/<run-id>/state.json --node execute --result pass|fail|gap --reason "<short reason>"
```

For a compiled route, before its first execution, record the actual outcome and simplest direct baseline; a missing or unauthorized trial is a limitation, not a pass. Use the command the dispatch prints:

```bash
python3 scripts/graph-loop.py review-strategy <state.json> --baseline "observed direct result or limitation" --outcome-check "user-visible outcome" --assumption "premise to test" --approach "smallest path"
```

After two failed attempts the runner pauses even if the error text changes. Inspect the actual product and challenge the premise. Run `review-strategy` with a materially different next approach or close the run. This is a decision record, not a claim that the approach works or a waiver of any gate or limit. Apply the same two-attempt stop rule to work without graph state.

`run-check` runs `verify_cmd` without a shell and advances the state machine from
the real exit code. A command can chain steps with `&&`, start with `cd DIR`, and
set `NAME=value`. Put pipes, redirects, globs, and `$` expansion in a script, or
pass a `list[str]` argv in `graph.json`. If the command cannot start, `run-check`
exits 2 and the node keeps its iterations.

For a route with a command gate, for parallel workers, and for Medium or Complex
work, `build-dispatch.py` opens the run itself and prints its state file and the exact
commands. Finish that run. Other work has nothing to enforce, so no run opens.
`VEXJOY_GRAPH_RUN=0` turns this off.

```bash
python3 scripts/graph-loop.py reject <state.json> --approach "<idea>" --why "<who refused it and why>"
python3 scripts/graph-loop.py allow-edit <state.json> --path "<file>" --reason "<why the task needs it>"
python3 scripts/graph-loop.py close <state.json> --reason "<why the run will not finish>"
```

Record a refused approach with `reject` at once: every later failure and `status`
repeat it. `graph-run-guard.py` wakes a session once when it stops with its run
open or blocked, and restores the open run after a compaction. It never blocks.

Read `next_nodes` and `run_status` in each result to choose the next step. Do not
work out readiness yourself. Give parallel workers one node each: updates are locked.

## Blind build gate

`build-dispatch.py` adds a build proof to the verify node, so the run ends only when `blind-build.py verify` exits 0.

| Route | Build proof |
|---|---|
| Medium or complex, one part | `blind`: two builders, a hidden check, two reviewers |
| `workers` on separate parts | `review`: one build, the hidden check, two reviewers |
| Trivial or simple | None. If it changes more than 3 code files that are not tests, the gate fails: dispatch it again as medium with `blind-build.py start --mode review --since COMMIT` |
| A skill that builds nothing (review, research, writing, PR work) or `review-only` | None |

`"build"` in the route sets the mode by hand. `"off"` needs `"build_reason"`, and the summary shows it to the user.

- Two rounds of review at most. After that, `verdict` ships a version that passes everything or says that none did.
- Report every claim: what reproduced, what did not, and what was fixed.
- Name the models in each seat. Builders and reviewers on one model share its blind spots, so say when that happened.

## Lanes and the merge queue

Large work splits into lanes, one worktree and branch each. No lane writes to `main`.

| Lane | Owns |
|---|---|
| Coordinator (main thread) | Strategy, triage, audits, `submit`, and the queue |
| Feature | Builds and fixes |
| Performance | Build and run speed, measured with `bench-abba.py` |

`merge-queue.py` replays submitted commits on `main` in batches of at most 3, and core files go alone. It gates the exact
commit it pushes. When a batch fails, it finds the fault by bisection, bounces it, and lands the rest. A bounced entry goes
back to its lane with the reason that `status` shows.

## Choose the shape

- Use a plain loop when one agent can hold the task. Use a graph only for real
  parallel work, a separate verifier, or a run that must resume.
- Draw an edge only for a real dependency: a data handoff, a shared file, or a
  shared limit. Two workers that write the same file need an edge between them.
- Give each worker a contract: its input, its write scope, the result to return,
  and its done condition. The result names the artifact, the open problems, and
  what was checked. "Done" is not a result.
- Give a `rubric` gate to a worker that did not do the work, and compare its
  verdict with observable output.
- Read the actual external state before you retry a step with outside effects. A
  saved result does not prove that the effect happened once.
- Stop for user approval before irreversible or outward-facing steps.

## Graph invariants

- **Skills belong on workers.** In graph/fan-out runs, the orchestrator holds
  only the graph topology, hard gates, and dispatch calls. Each worker node
  loads only its own `skill` and scoped `stack`. Deterministic `command`
  `verify` nodes carry no skills (only `rubric` gates carry a grader skill).
  Single-node `Trivial`/`Simple` runs keep the fast-path in-thread.
- **Deterministic hard gate required.** Every `loop` node must either declare
  `verify_cmd` or route on `pass` to a `verify` node. Every `verify` node must
  declare a deterministic `verify_cmd` (exit code, byte/schema check, or unit
  test) unless it explicitly sets `gate_kind: "rubric"` for a subjective
  artifact with no mechanical check.
- **A gate cannot be waved through.** Only a ready node advances. A node with
  `verify_cmd` passes only through `run-check`. A `rubric` `verify` node passes
  only with `--evidence`. A `done` or `blocked` node does not advance. A check result is
  refused if the node changed while the check ran.
- **A command gate is named, never guessed.** Set `verify_cmd`, or start
  `acceptance` with the command in backticks. Other text gives a `rubric` gate, and
  the plan says so. An explicit `verify_cmd` that cannot be parsed is an error. Only
  the exit code decides: text after `->` is not compared.
- **Edges set the order.** `pass` and `always` edges must not form a cycle; the
  order of `nodes` never matters. `fail` edges and `on_fail` return to an earlier
  node, and every node after it runs again. An `always` edge also fires when its
  source is blocked, for cleanup and reports.
- **Send a failure to its cause.** A failed fan-out reopens every worker. When you
  know which one failed, pass `--retry worker-2`.
- **Bounded loops only.** Every node enforces a positive `max_iterations`
  (defaults: `task=3`, `loop=5`, `fanout=2`, `verify=3`, `builder=1`) and
  every graph enforces `max_total_iterations` (default `20`).
- **Strategy before more rounds.** Two failed attempts since the last recorded strategy pause the run before another retry, regardless of changing signatures. Review the outcome, the direct baseline and a different approach. Preserve the existing stall, builder, and iteration caps; a strategy review grants no extra attempts. A failing gate that measures the wrong thing is a reason to reconsider the approach, not to game the gate.
- **No self-loops on `pass` or `always`.** Cycles must go through a failure or
  verification edge so runs terminate.
- **No criteria gaming.** Never satisfy a `verify` node by weakening a hook,
  gate, test, or check. Stop and report the conflict if that is the only path.
  Every gate but the builder's compares the work tree with the start of the run. It
  fails when a test that existed then lost or changed a line, was deleted, or gained
  a skip. New tests and added lines are fine. With `write_scope`, any change outside
  it fails too. Name expected edits in `test_edits`, or record one with `allow-edit`;
  `status` shows each one, so report it to the user. A new
  dispatch of the same work keeps the first run's starting point. Pulled upstream changes do
  not count. The guard warns on stderr when it cannot check: no git repository, or a nested
  one. Parallel runs in one tree
  see each other's files: give them worktrees or one shared scope. It does not see an early `return` in a test, and the state file is not tamper-proof.
- **Builder nodes are gated.** A `builder` node must declare `verify_cmd` or
  route to a `verify` node. A source node can escalate to a builder node at
  most once per run (`gap_already_escalated` prevents infinite self-building). The
  source waits for the builder, and a node that spent its budget first gets one
  more try. A builder budget covers one escalation. When the builder passes, the nodes it returns to run again.
- **Observable transitions.** Every init, advance, loop-back, block, and
  escalation appends a structured JSONL event to `.graph/<run-id>/events.jsonl`
  with timestamp, node id, iteration, result, transition, reason, and duration.
- **Resumable state.** `init` never overwrites a run, and `.graph/` ignores itself
  in git. Resume interrupted runs from `.graph/<run-id>/state.json`
  instead of re-deriving progress from conversation history.

## Builder-node escalation contract

When an `execute` or `verify` node hits a missing capability (`gap`), the graph
routes to a `builder` node with skill `toolkit`:

1. Check whether an existing skill or reference owns the domain before
   scaffolding a new one.
2. Scaffold the smallest candidate artifact (skill reference first, new skill
   only when no skill fits, or workflow scaffold via `pipeline-scaffolder`).
3. Clear every `audit-factory-drift.py` finding that names the candidate (it
   exits 0 either way) and run targeted tests, then pass the builder node with `run-check --node builder`, which runs
   `validate-references.py`.
4. Return control to `verify` (or the originating node) so the original goal
   completes using the new capability.
5. Respect the repository's public-versus-private boundary and approval gates;
   never write personal data, prompts, or secrets into generated repo files.
