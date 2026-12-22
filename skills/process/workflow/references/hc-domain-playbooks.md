# Domain playbooks

SPEC values for common domains. Load in Phase 1 and fill in the project's paths and numbers. A playbook never replaces the baseline: the Phase 2 variance check still applies on this machine.

`scripts/bench-frames.mjs` and `scripts/bench-http.py` print one number per run. If a flag here differs from `--help`, the script wins.

## Game frame rate

- **METRIC:** p1-low FPS, higher is better. The mean hides stutter.
- **MEASURE:** `node scripts/bench-frames.mjs --url http://127.0.0.1:<port>/<scene> --frames 600 --warmup 120 --runs 5 --seed <n> --json`. It prints the median p1-low. The page must read `window.__BENCH_SEED__`. `--max-spread` makes a noisy run exit 3; `--width` and `--height` pin the viewport.
- **FIXTURE:** one scene, scripted input trace, entity count, seed, viewport, device pixel ratio, and browser build. Record the checksum of the trace and scene.
- **FLOOR:** the trace completes with no uncaught exception, and end state (score, entity count, seeded positions) equals the baseline.

## Game design quality

- **METRIC:** one countable proxy defined by the review packet, such as criteria covered. Do not climb a taste score.
- **MEASURE:** re-run the same capability packet. Pin the build SHA, packet IDs, and scope.
- **Candidates:** only items the packet marks Fix now.
- **FLOOR:** no other packet criterion gets worse.

## HTTP API latency

- **METRIC:** p99 in ms, lower is better. Track p50, but do not climb on it.
- **MEASURE:** `python3 scripts/bench-http.py --url http://127.0.0.1:<port> --fixture requests.jsonl --requests 2000 --concurrency <n> --warmup 20 --runs 5 --metric p99`. `--json` reports the fixture's SHA-256. A remote host needs `--allow-remote`.
- **FIXTURE:** fixed request corpus and concurrency, seeded database with a recorded checksum, no external network in the measured path.
- **FLOOR:** contract tests pass, and every request returns its baseline status and body shape.

## CI time

- **METRIC:** critical-path wall-clock, not the sum of job times.
- **MEASURE:** `gh run view <id> --json jobs`, on runs of the same commit and with the same cache state.
- **FLOOR:** the same jobs, collected-test count, and required checks. Removing a check is not a speedup.

## Test suite time

- **METRIC:** wall-clock, N >= 10, with a fixed worker count.
- **FLOOR:** the same collected-test count, with no new skips.

## Bundle size

- **METRIC:** compressed bytes of the initial route, not total build output.
- **MEASURE:** `brotli -c <initial-route files> | wc -c`. Build twice first to prove the build is reproducible.
- **FLOOR:** the route renders and its tests pass. Bytes moved into an eager second request do not count.

## Memory

- **METRIC:** peak RSS for footprint, or the RSS slope over repeated identical work for a leak. Choose one.
- **FLOOR:** the same work completes with the same output.

## LLM token cost

- **METRIC:** median total tokens per completed task, retries included.
- **FIXTURE:** a pinned corpus of at least 30 tasks, one model, one configuration.
- **FLOOR:** the success rate does not fall below the baseline.

## Rubric scores

Prefer an exit code. If only a rubric exists, freeze it at SPEC, grade with a fresh agent that sees the same evidence each time, and take N >= 5 gradings to measure variance.

Do not hill climb art direction, voice, creative direction, or architecture. Those need a judgment, not a loop.
