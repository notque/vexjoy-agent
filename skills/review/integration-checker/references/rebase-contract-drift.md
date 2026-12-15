# Post-rebase contract drift

A clean rebase proves only that git found no textual conflict. Upstream can
still change a function's parameters, return shape, or behavior while the
branch adds a new call to it. Both sides merge cleanly, and the combined code
breaks. `scripts/check-rebase-contract-drift.py` finds those overlaps
deterministically. You then verify each one.

## When to run

| Moment | Command |
|---|---|
| After `git rebase` or `git pull --rebase` on a feature branch | `python3 ~/.claude/scripts/check-rebase-contract-drift.py` |
| Before a rebase, to preview drift | Same command; with no rebase in the reflog it uses the merge-base |
| Landing a PR rebased onto a pinned base | `python3 ~/.claude/scripts/check-rebase-contract-drift.py --upstream "temp/land-pr-$prnum"` |
| Reflog expired, or you need a wider window | Add `--base <old-fork-commit>` |

Add `--json` for machine output. The script never fetches; fetch first if
`origin/main` is stale.

## What it compares

- **Upstream delta:** `base..upstream`. Public symbols whose definition
  changed or was removed: Go exported functions, methods, types, vars, and
  consts; Python public functions, classes, methods, and module constants;
  TS/JS exports, `export { a }` lists, and CommonJS exports.
- **Branch delta:** `onto..HEAD`, where `onto = merge-base(HEAD, upstream)`.
  Only lines the branch added are scanned for imports and calls.
- **Base:** `--base`, else the merge-base of the branch tip before the
  latest rebase that moved the base (from the branch reflog) and upstream,
  else `onto`. A later `rebase -i` squash on the same base is skipped.
- **Upstream ref:** `--upstream`, else the first of `origin/main`,
  `origin/master`, `main`, and `master` that resolves.

Matches stay within one language family. Names the branch defines itself
and very generic names (`main`, `init`, `constructor`) are skipped.

## Reading the result

| Field | Meaning |
|---|---|
| `status: overlap` | At least one changed upstream symbol is imported or called by branch code |
| `status: clean` | Nothing overlaps; `low_confidence_overlaps` may still list mentions |
| `status: skipped` | No upstream ref, no merge-base, or not a git repo; read `reason_codes` |
| `change` | `signature_changed`, `body_changed`, or `removed` |
| `confidence` | `high`: an import or call in a file bound to the upstream module; `low`: everything else |
| `bound` (per reference) | The file is the upstream file, shares its Go package directory, imports the symbol or its class from the upstream module, or calls it through the module, package, or an alias |

A name-only match is never high: an upstream `run` does not bind
`subprocess.run(`, and an upstream `Store.get` does not bind `{}.get(`.

| Reason code | Meaning |
|---|---|
| `upstream_origin_main` / `upstream_fallback_<ref>` / `upstream_explicit` | Upstream ref used |
| `upstream_missing` / `upstream_explicit_missing` | No upstream ref resolved; status is `skipped` |
| `base_reflog_pre_rebase` | Base came from the pre-rebase tip in the branch reflog |
| `base_reflog_skipped_noop_rebase` | A newer rebase kept the same base (squash or reorder) and was skipped |
| `base_no_rebase_in_reflog`, `base_detached_head`, `base_reflog_empty`, `base_reflog_truncated`, `base_reflog_rebase_noop` | Reflog gave no usable base; falls back to `base_merge_base` |
| `base_explicit` / `base_explicit_missing` | `--base` used, or it did not resolve |
| `no_upstream_changes`, `no_upstream_source_changes`, `no_branch_source_changes` | Nothing to compare |
| `parse_error` | A Python file failed to parse; listed in `parse_errors` |

## Contract-verification pass

Do this for each `overlap` entry, highest risk first: `removed`, then
`signature_changed`, then `body_changed`.

1. Read the upstream change: `git diff <base> <upstream> -- <upstream_file>`.
2. Read each listed branch reference and its call shape.
3. Check the contract: argument count, order, names, and defaults; return
   shape; raised errors; side effects; and any changed precondition.
4. Run the tests that exercise the branch call sites. If no test covers a
   call site, add one or record the gap.
5. Record each overlap as `VERIFIED`, `FIXED`, or `MISMATCH` with evidence.
   A `MISMATCH` is a high-confidence contract finding (Phase 2 FAIL).

Treat `low_confidence_overlaps` as a reading list. Check an entry when its
reference is a type or interface use, or a load by file path (`importlib`,
`spec_from_file_location`) that binding cannot see.

## Advisory first, strict by opt-in

The default exit code is 0. `--strict` exits 1 on any high-confidence
overlap, so a pipeline can opt into blocking. `skipped` never blocks.

Every run writes one telemetry line to stderr:
`check-rebase-contract-drift: {"event": "rebase_contract_drift", ...}`.
Add `--telemetry-log PATH` to append it as JSONL.

**Promotion signal.** Two sources feed it:

- The JSONL log gives the flag rate: `overlap` runs divided by runs whose
  status is not `skipped`.
- The integration-checker reports give the outcome of each overlap:
  `VERIFIED`, `FIXED`, or `MISMATCH`.

Promote a repo to `--strict` when all of these hold:

- The log holds at least 20 non-skipped runs.
- The flag rate is 20% or less.
- At least half of the reported overlap outcomes are `FIXED` or `MISMATCH`.

Keep the repo advisory while most overlaps end `VERIFIED` with no change.

## Limits

- Go and TS/JS definitions come from line patterns, not a parser. Multi-line
  signatures fall back to `body_changed`.
- A member call is bound through its class name in the same file. A file
  that imports two classes with the same method name can still collide.
- Modules loaded by path (`importlib`, hyphenated script names) never bind,
  so their callers stay low confidence.
- Branch references come from added lines only. An unchanged branch line that
  already called the symbol before the rebase is out of scope; integration
  tests cover it.
- Re-exports through barrels or `__init__.py` are matched by name, not traced.
