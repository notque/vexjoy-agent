# Standards resolution

Users say "make X follow our rules", "bring it up to standard", "polish it",
or "improve X" without naming a skill or a standards file. Resolve those
words to the right skill, standards, and finish line yourself, so the user
never has to remember any names.

## 1. Find the target

- A named project: look for a repo of that name in the current workspace,
  its parent, or the user's home checkouts. No name: the current repo.
- Read the target's own `AGENTS.md` or `CLAUDE.md` before planning; its
  rules join the standards below.

## 2. Classify the target from its files

| Evidence in the target | Domain |
|---|---|
| Game loop, canvas/WebGL/Three.js/Phaser/Unity/Unreal, sprites, levels, matches, a game title in the README | Game |
| Web or app UI: components, pages, routes, CSS, React/Vue/Svelte | UI |
| A command-line entry point, argparse/cobra/clap, `--help` | CLI |
| Servers, workers, queues, jobs, databases, syncs | Service or data |

Several can apply. A browser game with a backend is Game plus Service.

## 3. Load the domain's skill and standards

| Domain | Skill | Standards to load and apply |
|---|---|---|
| Game | `game-dev` (plus `frontend` for web UI work) | `console-game-ui.md`, `interaction-feel.md`, `make-the-movie.md` |
| UI | `frontend` | `interaction-feel.md`, `ui-design-judgment.md` |
| CLI | `cli-design` | `interaction-feel.md` (CLI rows) |
| Service or data | `programming` (or `data`) | `system-correctness.md`, telemetry and issue surfacing (`base-instructions.md`, `skills/review/review/references/reviewer-system/observability.md`) |
| Every domain | `testing` in the stack | `system-correctness.md` vacuous truth: verification ran on a nonzero count; diagnostic telemetry surfaces failures, retries, and fallbacks instead of hiding them silently (`base-instructions.md`) |

All standards live in `skills/shared-patterns/`.

## 4. Default shape: audit, fix, verify

Unless the user asked only for a review or a plan:

1. **Audit** every surface in scope (for a game: loading, title, onboarding,
   menus, HUD, play, results, settings) against each loaded standard. Write
   a ranked gap list: surface, rule, what is wrong.
2. **Fix** highest impact first. Each fix names the rule it satisfies.
3. **Verify** with the standards' own checks: `scripts/game-ui-check.py`,
   screenshots at 1280x720 and 1920x1080 and the phone size, keyboard-only and
   gamepad navigation, the target's tests (nonzero count).
4. **Done** when every gap on the list is fixed or reported as blocked, and
   every check passes. Report the gap list with before and after.

## 5. "Improve" means edit, unless asked for plans

"Improve X", "make X better", or "fix X up" with a target means do the work
through the domain skill above. Route to the `improve` advisor skill only
when the user asks for an audit, ranked plans, or handoff plans without
edits ("what should we improve", "write plans", "audit only").

## 6. Scope

- A large target (many screens or modules): audit everything, then fix in
  batches, one PR per batch, so each lands reviewable.
- Approval gates still apply: deploys, data changes, and public exposure follow
  the host's rules and the target's own `AGENTS.md`.
