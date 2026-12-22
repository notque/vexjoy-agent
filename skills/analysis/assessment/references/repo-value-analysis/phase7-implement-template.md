# Building the recommendations

Dispatch one `general-purpose` worker for each HIGH recommendation whose audit says MISSING or PARTIAL. Run them in parallel when they touch different files and in order when they share files. Mark one DEFERRED after 10 minutes without a result.

## Worker prompt

```text
Build one capability for this toolkit, based on a review of an external repository.

Recommendation: {title}
Gap: {MISSING | PARTIAL}
What the external repository does: {summary}
What we have now: {current state}
What to build: {deliverable}

Read docs/PHILOSOPHY.md first. Then:

1. The external repository is research, not a source to import. Copy none of its code, names, or layout. Rebuild the idea in our structure.
2. Search skills/ and scripts/ for a component that already covers this domain, and extend it. Prefer a reference file on an existing skill over a new skill. Never add an agent to the repo.
3. Work a program can do goes in a script. Leave judgment to the model.
4. A new reference needs a row in its skill's loading table. A new skill needs triggers in its frontmatter; then run python3 scripts/generate-skill-index.py and python3 scripts/check-routing-drift.py.
5. Validate: ruff check and ruff format --check with --config pyproject.toml for Python; python3 scripts/validate-references.py --check-placeholders and --check-size for references.
6. Work on a feature branch, never on main.

Report: DONE or DEFERRED with the reason, branch, files created and changed, each check with its result, and which existing component you extended.
```

Add the skill the worker must load: `programming` for Python or Go, `frontend` for web UI, `toolkit` for skill structure and routing, `writing` for docs.

## When to defer

Defer, with a concrete reason, when the approach needs an ADR first, when it depends on a key or service we do not have, when it spans 5 or more files across domains, or when it would redesign an existing component. "Too complex" is not a reason.
