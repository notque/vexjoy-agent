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

`run-check` parses `verify_cmd` without a shell (`shell=False`) and advances
the state machine from the real exit code. Passing a `list[str]` argv in
`graph.json` is also supported for commands with complex quoting.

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
- **Bounded loops only.** Every node enforces a positive `max_iterations`
  (defaults: `task=3`, `loop=5`, `fanout=2`, `verify=3`, `builder=1`) and
  every graph enforces `max_total_iterations` (default `20`).
- **No self-loops on `pass` or `always`.** Cycles must go through a failure or
  verification edge so runs terminate.
- **No criteria gaming.** Never satisfy a `verify` node by weakening a hook,
  gate, test, or check. Stop and report the conflict if that is the only path.
- **Builder nodes are gated.** A `builder` node must declare `verify_cmd` or
  route to a `verify` node. A source node can escalate to a builder node at
  most once per run (`gap_already_escalated` prevents infinite self-building).
- **Observable transitions.** Every init, advance, loop-back, block, and
  escalation appends a structured JSONL event to `.graph/<run-id>/events.jsonl`
  with timestamp, node id, iteration, result, transition, reason, and duration.
- **Resumable state.** Resume interrupted runs from `.graph/<run-id>/state.json`
  instead of re-deriving progress from conversation history.

## Builder-node escalation contract

When an `execute` or `verify` node hits a missing capability (`gap`), the graph
routes to a `builder` node with skill `toolkit`:

1. Check whether an existing skill or reference owns the domain before
   scaffolding a new one.
2. Scaffold the smallest candidate artifact (skill reference first, new skill
   only when no skill fits, or workflow scaffold via `pipeline-scaffolder`).
3. Gate the candidate with deterministic checks (`validate-references.py`,
   `audit-factory-drift.py`, and targeted tests) before marking the builder
   node `pass`.
4. Return control to `verify` (or the originating node) so the original goal
   completes using the new capability.
5. Respect the repository's public-versus-private boundary and approval gates;
   never write personal data, prompts, or secrets into generated repo files.
