# Plan 016: the prompt hook stops loading the HTTP stack on every prompt

> **Executor instructions**: follow this plan step by step. Run every
> verification command and confirm the expected result before the next step.
> If a STOP condition occurs, stop and report. Do not improvise. Do not run
> any step marked OWNER-GATED. A reviewer dispatched you and maintains
> `plans/README.md`; do not edit it.
>
> **Drift check (run first)**: `git diff --stat 4dd6e55c..HEAD -- scripts/jev_router_common.py scripts/jev_alt_model.py scripts/jev_vercel.py scripts/jev_transport.py scripts/jev_model_routing.py hooks/jev-model-route-userprompt.py`
> If an in-scope file changed, compare the "Current state" excerpts with the
> live code. A mismatch is a STOP condition.

## Status

- **Priority**: P1
- **Effort**: S
- **Risk**: LOW (import timing only; network behaviour unchanged)
- **Depends on**: none
- **Category**: perf
- **Kind**: fix
- **Planned at**: commit `4dd6e55c`, 2026-12-04

## Why this matters

`hooks/jev-model-route-userprompt.py` runs on every user prompt and takes
about 158 ms; the other five UserPromptSubmit hooks take 37-48 ms. Claude Code
runs them in parallel, so this one hook sets the delay before every prompt is
processed. A cProfile of one run (124 ms in-process) shows 101 ms spent
importing `scripts/jev_model_routing.py`, of which 63 ms is
`scripts/jev_router_common.py`, and 36 ms of that is building a urllib opener
at import time. `import urllib.request` alone costs about 34 ms on this host.
The hook imports `jev_model_routing` only to call cheap functions such as
`is_trivially_skippable` before it decides whether any network call happens.
Making network setup lazy should take the hook to roughly the 40-50 ms of its
siblings, cutting about 100 ms from every prompt.

## Current state

- `hooks/jev-model-route-userprompt.py:625-640`: imports `jev_model_routing`
  and calls `jev_model_routing.is_trivially_skippable(prompt)` on every
  non-empty prompt.
- `scripts/jev_model_routing.py:37-39`: module-level `import jev_choice`,
  `import jev_router_common`, `import jev_transport`.
- `scripts/jev_transport.py:26-30`: module-level imports of `jev_alt_model`,
  `jev_images`, `jev_limits`, `jev_router_common`, `jev_vercel`.
- `scripts/jev_router_common.py:34-35` `import urllib.error`,
  `import urllib.request`; lines 418-430:

  ```python
  class _NoRedirect(urllib.request.HTTPRedirectHandler):
      """Refuse every redirect: urllib would resend the Authorization header to the new host."""

      def redirect_request(self, *_args: object, **_kwargs: object) -> None:
          return None


  _OPENER = urllib.request.build_opener(_NoRedirect)


  def _open_url(request: urllib.request.Request, timeout: float):
      """Open one request on the pinned endpoint without following redirects."""
      return _OPENER.open(request, timeout=timeout)
  ```

  Also used at lines 511, 546, 705, 723, 746 (`urllib.error.HTTPError`,
  `urllib.request.Request`).
- `scripts/jev_alt_model.py:62-69,244`: the same `_NoRedirect` and
  module-level `build_opener` pattern.
- Files use `from __future__ import annotations`, so type hints that name
  `urllib` types need no runtime import.

Conventions: stdlib only; keep the no-redirect guarantee exactly (it stops the
Authorization header from going to another host). Tests in `scripts/tests/`
patch module attributes; search them before renaming anything:
`grep -rn "_OPENER\|_open_url\|urllib" scripts/tests hooks/tests`.

## Commands you will need

| Purpose | Command | Expected on success |
|---|---|---|
| Import profile | `python3 -X importtime -c "import sys; sys.path.insert(0,'scripts'); import jev_model_routing" 2>&1 \| sort -t'\|' -k2 -n \| tail -15` | shows the heaviest imports |
| Hook timing | see Step 4 | median printed |
| Lint | `ruff check . --config pyproject.toml` | exit 0 |
| Format | `ruff format --check . --config pyproject.toml` | exit 0 |
| Types | `mypy hooks/lib scripts/vexinstall scripts/lib` | exit 0 |
| Tests | `python3 -m pytest scripts/tests hooks/tests -q -n 4 -k "jev or router or model_route"` | all pass |
| Full tests | `python3 -m pytest -q -n 4 -m "not performance"` | all pass |

## Scope

**In scope:** `scripts/jev_router_common.py`, `scripts/jev_alt_model.py`,
`scripts/jev_vercel.py`, `scripts/jev_transport.py`, `scripts/jev_images.py`,
`scripts/jev_model_routing.py` (only to defer imports), and the tests that
patch the moved names.

**Out of scope:** the hook's routing logic, endpoint URLs, the pinned model,
timeouts, retry rules, redaction, and any network behaviour. Do not make a
network request while testing.

## Git workflow

- Work on the branch you are given. One commit. Message: one lowercase
  past-tense line (e.g. `deferred the jev http stack to first use so the
  prompt hook stops paying ~100ms on every prompt`), blank line,
  `Verified-By: tests`, then
  `Claude-Session: https://claude.ai/code/session_01Abga1tQ8oGgKQRRdGubGMc`.
- Do not push, open a PR, or merge.

## Steps

### Step 1: measure the baseline

Run the import profile and Step 4 timing; record the numbers.

**Verify**: you have a baseline median for the hook and the top import costs.

### Step 2: build openers on first use

In `jev_router_common.py` and `jev_alt_model.py`, replace the module-level
`build_opener` with a cached getter (for example a `functools.cache`d
`_opener()`), keeping the `_NoRedirect` handler semantics. Move
`import urllib.request` / `urllib.error` into the functions that need them, or
behind the getter. Apply the same to any other module-level network or SSL
setup the import profile shows in `jev_vercel.py`, `jev_transport.py`, or
`jev_images.py`. Keep public names that tests or other scripts use; if a test
patches `_OPENER`, update the test to patch the getter.

**Verify**: `python3 -c "import sys; sys.path.insert(0,'scripts'); import jev_model_routing; print('urllib.request' in sys.modules)"` → `False`.

### Step 3: tests for the no-redirect guarantee

Add a test (model after the nearest existing test in `scripts/tests/` for
`jev_router_common`) that the lazily built opener still refuses redirects:
`_NoRedirect().redirect_request(...)` returns `None` and the opener's handlers
include `_NoRedirect`. Add one asserting `import jev_model_routing` does not
import `urllib.request`.

**Verify**: the targeted pytest command passes with the new tests.

### Step 4: measure after

```bash
U='{"session_id":"bench-x","hook_event_name":"UserPromptSubmit","prompt":"refactor the parser to stream input","cwd":"'"$PWD"'"}'
for i in $(seq 15); do s=$(date +%s%N); echo "$U" | HOME=$(mktemp -d) nice -n 10 python3 hooks/jev-model-route-userprompt.py >/dev/null 2>&1; echo $(( ($(date +%s%N)-s)/1000000 )); done | sort -n | sed -n 8p
```

Use a throwaway HOME so no state lands in the real `~/.claude`, and make sure
no API key is set in that shell so no request can go out. If the hook spawns a
background classifier, confirm it exits and no process is left.

**Verify**: median at least 60 ms lower than the Step 1 baseline.

### Step 5: full checks and commit

**Verify**: lint, format, mypy, full tests exit 0; `git status --short` only in-scope files; commit.

## Done criteria

- [ ] `import jev_model_routing` leaves `urllib.request` unimported
- [ ] Hook median at least 60 ms below baseline (report both numbers)
- [ ] No-redirect test passes
- [ ] Lint, format, mypy, full test run exit 0
- [ ] No process from the test left running (`ps -eo pid,args | grep jev`)

## STOP conditions

- Deferring an import changes behaviour that a test checks and the test is not about import timing.
- The saving is under 30 ms after Step 2 (the cost is elsewhere; report the profile).
- Anything would send a network request or need an API key.

## Maintenance notes

- New module-level network setup in any `jev_*` module brings the cost back;
  the "does not import urllib.request" test guards the hook path.
