# System correctness

Four properties to check whenever you design, build, or review concurrent,
distributed, async, or stateful code: queues, workers, locks, retries,
caches, syncs, loaders, and anything with more than one actor. Apply each one
that fits; say in the report how the code meets it.

| # | Property | Rule | Check |
|---|---|---|---|
| 1 | **Liveness** | Doing nothing is always safe, but a useful system must also make progress. Every wait, loop, retry, and load ends: in success, a timeout, or a clear error | Every await, poll, retry, and spinner has a bound (timeout, max attempts, backoff cap) and a visible failure path |
| 2 | **Deadlock freedom** | If waiting can form a circle, it eventually will. Have a rule that breaks the circle | Locks are taken in one global order, or with timeouts; no two jobs, services, or promises wait on each other; queues can't fill so that producer and consumer both block |
| 3 | **Linearizability** | Once something is confirmed, every part of the system must agree it happened. Decide per value: some may catch up later (like counts, view totals), others must never disagree (balances, inventory, permissions, payments) | Strongly consistent values are read from the source of truth after the confirm; eventually consistent values say so and converge |
| 4 | **Vacuous truth** | "Everything passed" over an empty set proves nothing | See below |

## Vacuous truth

A check that ran on nothing passed vacuously. Treat it as not run:

- Confirm the test count is above zero and covers the changed code; "0 tests
  collected", an empty glob, or a skipped suite is a failure to verify, not a
  pass.
- A validator over an empty file list, a loop that never executed, or a
  filter that matched nothing proves nothing: check the count.
- In reports, state how many tests or items each check covered.
