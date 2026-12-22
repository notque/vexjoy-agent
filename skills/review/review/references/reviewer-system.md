# System lenses

Pick 1 to 3 lenses that match the request; a deep review of few beats a shallow review of many. For a diff that changes runtime behavior, external calls, retries, fallbacks, or bug fixes, always include `silent-failures` and `observability` together. A full system review uses all nine, with at most 3 findings per lens.

| Lens | Look for |
|---|---|
| security | Load `~/.claude/skills/security/references/coverage.md` and its matching `domain-classes.md` sections |
| concurrency | Races, leaks, deadlocks, and work that outlives cancellation |
| silent-failures | Swallowed errors, ignored returns, and fallbacks that hide the cause |
| error-messages | Whether the reader can act on it, and whether it leaks internals to users |
| observability | New behavior, retries, fallbacks, and fixed bugs with no log, counter, timing, or reason code; secrets or personal data in logs |
| api-contract | Breaking changes for existing consumers, status codes, schema validation |
| migration-safety | Rollback, old and new code running at once, deprecation path |
| dependency-audit | Known CVEs, licenses, deprecated or unused packages. Run the ecosystem's audit tool |
| docs-validator | README, `AGENTS.md`, CI, and build files that no longer match the code |

For BSI Grundschutz, KRITIS, or NIS2, load [german-it-security.md](reviewer-system/german-it-security.md).

Merge one defect seen through two lenses into one finding with both tags.

## Findings

Read the repository `AGENTS.md` and the target files in full before you judge. Trace callers and data flow.

- Report only the findings that matter most in each lens.
- Each finding has `file:line`, a severity (CRITICAL, HIGH, MEDIUM, or LOW), the command or read that proves it, and a one-sentence fix.
- Severity follows impact, not the effort of the fix. Start an unconfirmed finding with `Unverified:` and say what would confirm it.
- Review only. With `--fix`, finish the whole review before the first edit. You run with every tool, so nothing blocks a write: hold to this yourself.

Return, in this order:

```text
1. SCOPE: files, lenses, depth
2. CRITICAL (N)
3. HIGH (N)
4. MEDIUM (N)
5. LOW (N)
6. POSITIVE: at most 3, or "None noted."
7. VERDICT: PASS / NEEDS_CHANGES / BLOCK
```

Any CRITICAL means BLOCK. Any HIGH means NEEDS_CHANGES unless you justify an exception. A PASS with no findings says what you checked, which commands you ran, and what stays uncertain. Use no other verdict words: `scripts/validate-review-output.py` rejects them.
