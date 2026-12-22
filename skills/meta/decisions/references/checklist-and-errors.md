# Pre-ship checks and error handling

Before shipping, tick the checklist in `skills/shared-patterns/jev-production-lessons.md`. Then check these, which it does not cover:

- [ ] Ask every new question on a known positive and a known negative first. Drop one that reads the same on both (`references/images.md`).
- [ ] Keep change descriptions, diffs, and expected outcomes out of any comparison state.
- [ ] Judge a visual before/after with `scripts/visual_compare.py` (four-way asks, identical-image floor), never on one image order.
- [ ] Ask Score ladders one version per request, with no other version's image in it.
- [ ] Price image runs (about 1.5k Gemini or 2.4k Jev input tokens per 720x1280 image). Rerun `scripts/judge_calibration.py` after a
  model or provider change.
- [ ] Store missing, invalid, and unavailable answers as `unknown` with failure receipts, never as `no` or 0.
- [ ] Every script exits 0 on `--help` and returns valid JSON (`source != "error"`) on a real input.

## Error handling

### HTTP 422 on the request
- **Cause:** Schema mismatch. Choice expects `criteria` as a map; Noul uses `criteria.true`/`criteria.false`; Score uses a `criteria` list (no `options`, `min`, or `max` keys).
- **Fix:** Match `references/primitives.md` and validate against the live API.

### `max_tokens_exceeded` or oversized-request failures
- **Cause:** State plus questions exceed request limits (through Vercel AI Gateway, large requests can fail well below 64,000 tokens).
- **Fix:** Probe with a ~100-token request to confirm size as the cause. Let `jev_transport.evaluate` (or `jev_limits.split_and_run`) split into smaller requests, shrink state when state alone exceeds target, fit state in stages, and cap items per call (`references/state-and-budget.md`).

### HTTP 429 or 529 (direct), or 503 (Vercel AI Gateway)
- **Cause:** Rate limit (TPS/RPM) or transient overload; often self-inflicted by unpaced parallel runs or oversized Gateway requests.
- **Fix:** Price first with `scripts/jev-budget-check.py`. Keep peak load under 25% via cascades and concurrency caps, then apply exponential backoff with equal jitter (`jev_limits.backoff_delay`, base 0.5 s) honoring `Retry-After` as a floor and capping retries per run. Record every retried attempt. See `references/improve-and-calibrate.md`.

### HTTP 401 or 402
- **Cause:** Invalid credentials or exhausted credits.
- **Fix:** Let the breaker in `call_jev` halt sends immediately; keep API keys server-side only.

### Valid response, wrong decision
- **Cause:** Policy treats `score` as a level index or applies thresholds from the wrong primitive.
- **Fix:** Read `probabilities`, keep thresholds in policy, and check `references/improve-and-calibrate.md`.
