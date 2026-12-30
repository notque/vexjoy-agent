---
summary: "Developer map: dispatch model, adding components, shipping changes."
read_when:
  - "adding or changing a component"
  - "learning the dispatch model"
---

# For Developers

This guide covers dispatch, component creation, and shipping changes. Register new components with the router so users can request their work in plain English.

## Architecture in 60 Seconds

The main dispatch path is:

```
User request → Router (/do) → Skill (SKILL.md + references/) → Worker (main | general-purpose) → Script (*.py)
```

The router selects a skill for domain knowledge and procedure, and runs it on the main thread or dispatches a `general-purpose` worker (or private overlay agent) when isolation or fan-out pays. Scripts handle repeatable work. Hooks inject context, record telemetry, and enforce checks at lifecycle events.

## Directory Structure

```
skills/              Domain knowledge and workflow methodologies. One directory per skill, each with SKILL.md and optional references/
  INDEX.json         Generated skill index

agents/              Public agents retired (plans/009); holds generated INDEX.json (empty publicly) and optional overlay index

hooks/               Event-driven Python scripts. Fire on lifecycle events
  lib/               Shared utilities (hook_utils.py, learning_db_v2.py, route_events.py)
  tests/             Hook-specific tests

scripts/             Deterministic CLI tools. Python scripts for mechanical operations
  tests/             Script-specific tests

commands/            Slash command definitions

adr/                 Architecture Decision Records (gitignored, local working documents)
```

Two details matter. Generate, rather than hand-edit, `skills/INDEX.json` and `agents/INDEX.json` with `scripts/generate-skill-index.py` and `scripts/generate-agent-index.py`. The public agent index is empty since the specialist agents retired (plans/009); private overlay agents land in the gitignored local agents index. Hooks import shared code from `hooks/lib/`, never from each other.

### Private Skills

Keep non-public skills in `~/private-skills/`, using the same category structure:

```
~/private-skills/
└── content/
    └── my-custom-skill/
        ├── SKILL.md
        └── references/
```

Initialize it as a separate repository if you want version control:

```bash
mkdir -p ~/private-skills
cd ~/private-skills
git init
git add -A && git commit -m "initial private skills"
```

At session start, the sync hook deploys each category child containing `SKILL.md` to `~/.claude/skills/`; deleting that source directory removes the deployed copy on the next sync. Private and public skills follow the same conventions.

`hooks/pretool-private-name-leak-gate.py` blocks commits, pushes, and PR text that name a private component. It also blocks brand terms (a first name segment shared by two or more private components) and any term listed in `~/private-skills/.private-terms` (one per line, `#` comments), even when the term already appears on `main`. To check the whole tracked tree for the same terms, run `python3 scripts/private-term-audit.py`. It prints matching paths with the term redacted and exits 1 on any hit. Both read `~/private-skills`, or `~/pgh/private-skills` when that is where the repo lives, and no-op on machines with neither, such as CI. The gate allows a match when every repo the text can reach is a private GitHub repo: the remote a `git push` targets, every remote for `git commit` and `gh pr`, or the `gh pr --repo` value. It asks `gh api repos/OWNER/REPO` only after a match, and treats no remote, a non-GitHub URL, or a `gh` error as public. `private-term-audit.py` still reports every hit.

## Creating Components

Tell `/do` the component type, domain, and purpose. The creator handles structure, registration, and routing integration.

### Agents

```
/do create an agent for [your domain]
```

### Skills

```
/do create a skill for [your workflow]
```

### Hooks

```
/do create a hook for [your purpose]
```

## Key Architecture Points

Each component type has a distinct role:

- **Skills** (`skills/*/*/SKILL.md` + `references/`) carry both domain knowledge and phased methodology, gates, and verification.
- **Overlay Agents** (`~/private-skills/agents/*.md`, optional) provide private-overlay personas when installed; public specialist agents retired in `plans/009`.
- **Hooks** (`hooks/*.py`) respond to *events*. JSON in, JSON out, 50ms budget.
- **Scripts** (`scripts/*.py`) perform *deterministic* operations. Indexing, validation, linting.

Use scripts for mechanical work and agents or skills for contextual judgment.

The `/do` router connects the components. After creating one, test it with a request that should select it:

```
/do [request that should trigger your new component]
```

## Landing a change

Work in this repo lands without pull requests. `scripts/merge-queue.py` is the only writer to `main`:

1. **Branch** in a worktree.
2. **Build.** Medium and complex work goes through `scripts/blind-build.py`: two builders, a hidden check, two blind reviewers.
3. **Check** with `bash scripts/ci-local.sh --all`.
4. **Land**: `python3 scripts/merge-queue.py land --repo . --ref my-branch`. It runs the `presubmit` command, submits the commit, and works on the queue until your entry is decided. If another run holds the queue, it waits. Exit 0 means that your entry landed. Exit 1 means that presubmit failed, the entry bounced, or the queue stopped, and the reason is printed. Exit 2 means wrong use or a bad config.

`land` does two steps that you can also run apart. Neither runs `presubmit`:

- `python3 scripts/merge-queue.py submit --repo . --ref my-branch` queues the commit.
- `python3 scripts/merge-queue.py run --repo .` replays up to 3 entries on `main`, waits for the Linux, macOS, and Windows checks on that exact commit, and pushes it. A failing entry bounces, and the clean ones land.

The queue reuses a pass that is at most 24 hours old: for the health of `main` when the tree is the same, and for a candidate when the commit and the tip of `main` are the same. It never reuses a failure. When a gate gives no verdict, the queue always runs it on `main` for real, to tell an outage from a bad entry. To run every gate again, add `--fresh` to `land` or `run`.

Optional keys in `.vexjoy-queue.json`, read by the queue from `main` on origin and by `/do` from your working tree:

| Key | Value | Used by |
|---|---|---|
| `presubmit` | A quick shell command. `land` runs it in a clean checkout of the commit, where `origin/main` is the current tip. A failure or a timeout (`timeout_s`) submits nothing | `land` |
| `setup` | A shell command that prepares a fresh clone. `/do` passes it to `blind-build.py start --setup` | `/do` |
| `auto_land` | `true`: finished `/do` work lands without a request. `false`, the default: only after the user asks | `/do` |

### Checks before `main`

| Check | Fails when |
|---|---|
| `scripts/planted-bugs.py` | The tests miss a small bug planted in a changed line. Exempt a line with `# planted-bug: ok - reason` |
| `scripts/bench-abba.py` | A changed path takes more instructions, time, or memory than `main` in interleaved runs |
| `scripts/skill-eval.py gate`, local only | A skill changed and no blinded A/B eval shows that this exact text helps. Skipped on a machine without eval cases |
| `scripts/check-test-count.py` | A test job ran too few tests |
| `scripts/tests/test_race_sim.py` and the race tests | A seeded schedule finds a race. The same seed replays it |

### Rules and what enforces them

Each `AGENTS.md` rule that a program can judge has a check. "Proof" is a commit or test in which the check stops a real or planted breach.

| Rule | Enforced by | Proof |
|---|---|---|
| Commit subjects: one lowercase sentence, no type prefix, no final period | `scripts/check-message-style.py` in the `commit-msg` hook | `d42cf204`, `14b74e13`, `886f7086`, `265ce72a` |
| No Claude links or attribution in commits | `scripts/check-claude-links.py` in the `commit-msg` hook | `19fd266c` |
| Lint passes before a push | The `pre-push` hook runs `scripts/ci-local.sh` | `scripts/tests/test_pre_push_hook.py`, and nine past commits whose CI lint failed |
| Never a `CLAUDE.md` | `tests/test_agents_rules.py` | `7283b8e2` added one |
| No quoted prompts or personal attributions | `scripts/check-prompt-leak.py` in CI and `pre-commit` | `scripts/tests/test_no_prompt_leak.py` |
| No links into `adr/` | `scripts/validate-doc-links.py` | `2f2a7fe5`, `ad88070f` |
| No direct commits on `main` | `hooks/pretool-branch-safety.py` | `hooks/tests/test_pretool_branch_safety.py` |
| Only tested commits reach `main` | `scripts/merge-queue.py` and `.github/workflows/test.yml` | `scripts/tests/test_merge_queue.py`, and `scripts/tests/test_queue_every_failure.py` runs all 128 ways a batch of three can fail |
| Merge only on green checks in other repos | `hooks/ci-merge-gate.py` | `hooks/tests/test_ci_merge_gate.py` |
| Work is built, not only reported as built | `scripts/blind-build.py`, required by `scripts/graph-loop.py` for medium and complex work | `scripts/tests/test_blind_build.py` |
| A pass with zero tests proves nothing | `scripts/check-test-count.py` in CI | `scripts/tests/test_check_test_count.py` |
| Opus unless the user names another model; no effort past `high` | `scripts/build-dispatch.py` | `scripts/tests/test_build_dispatch.py` |
| A skill edit needs evidence | `scripts/skill-eval.py gate` in `scripts/ci-local.sh`, on machines that hold the eval cases | `scripts/tests/test_skill_eval.py` |

These stay judgment, because no program can tell: dense writing, past tense, craft, when to dispatch, when to ask, and untrusted content that is only persuasive.

### Pull requests

Contributors, and any other repo, use this cycle:

1. **Branch** from main (`feature/`, `fix/`, `refactor/` prefix)
2. **Implement** changes
3. **Review** using the risk-selected lane in `pr-workflow`
4. **Fix** confirmed findings and rerun affected checks
5. **Edit** the agent or skill file yourself when a finding should change behavior
6. **Commit** with one lowercase past-tense sentence (see Key Conventions)
7. **Push** to remote with tracking
8. **PR** creation via `gh pr create`
9. **CI** must pass
10. **Merge** after CI, required review, and authorization

The `pr-workflow` skill automates steps 3 through 9.

## Testing

Framework: pytest.

```bash
pytest -v                            # fast tier; the default markers skip slow, integration, and performance tests
pytest hooks/tests/ -v               # hook tests
pytest scripts/tests/ -v             # script tests
pytest hooks/tests/test_routing_decision_recorder.py -v   # single file
```

Test according to component type:

| Component | Approach |
|-----------|----------|
| Hooks | Feed JSON input, assert JSON output. Test happy path and silent path. Mock external deps. |
| Scripts | Test CLI interface. Deterministic: input X always produces output Y. |
| Agents/Skills | Use `skills/meta/toolkit/` methodology, validators, and review for quality assessment. |

Fixtures: `scripts/tests/fixtures/` for script test data. Hook tests inline their fixtures.

## Key Conventions

**Commit messages.** One lowercase past-tense sentence saying what changed and why, with no type prefix and no trailing period. The full rule is in [AGENTS.md](../AGENTS.md) (Writing style).

**Attribution.** No "Generated with Claude Code" or `Co-Authored-By` lines; the repo's `.claude/settings.json` sets `attribution` to empty strings. Session links stay out too.

**Branch safety.** Create feature branches for all work; the merge queue lands them. The `pretool-branch-safety.py` hook enforces this by blocking commits to protected branches.

**Review before push.** In any repo that is not a non-fork repo under your configured GitHub account (`VEXJOY_GH_ACCOUNT`, else the value `install.sh` records in `~/.claude/vexjoy/config.json`; with none, every repo needs a review), `pretool-review-before-push-gate.py` blocks `git push`, `git subtree push`, `gh pr create`, and `gh pr edit --base` until `/pr-review` has recorded the commit with `scripts/review-record.py mark`. Each fix commit needs its own review. Title, body, and label edits and `gh pr ready` pass. Not caught: git aliases (`git p`), nested `$( $(...) )` substitutions, and PR creation through `gh api`. Commands it cannot judge (an unresolvable `cd` or `GIT_DIR` target, `git $SUB push`) are denied. It fails closed on purpose: a repo under your account that also has a mirror or colleague remote, or an origin that uses an ssh host alias, counts as not mine and needs a review.

**Wabi-sabi in docs.** Sentence fragments where they're clear. Varied length. No "delve", "robust", "streamline", or "empower"; the full list is `scripts/data/banned-patterns.json`. The `scripts/scan-ai-patterns.py` script catches these.

**INDEX.json is generated.** Run the generation scripts. They parse frontmatter and build the index. Hand-edits get overwritten. A script that reads an index calls `ensure_fresh_indexes` in `scripts/lib/index_freshness.py` first: it regenerates an index that is missing or older than its sources, so a local check matches CI.

**Agent descriptions stay at or under 300 bytes.** Claude Code loads every agent description into each session, so a long one costs tokens on every turn. `scripts/validate-skill-frontmatter.py` fails an `agents/*.md` description over 300 bytes or one that holds an `<example>` block.

**Hooks live in hooks/.** Write there. The sync hook deploys to `~/.claude/hooks/` on session start.

**Scripts are deterministic.** No LLM calls. No judgment. If it involves reasoning, it is an agent or skill.

**50ms hook budget.** Hooks fire on every tool call or prompt. Keep them fast. Profile with `python3 scripts/benchmark-hooks.py`; it runs registered hooks in an isolated HOME and marks medians over 50 ms.

**Multiple Claude Code accounts.** Run 10+ isolated accounts on one machine using `CLAUDE_CONFIG_DIR`. Each account gets its own config directory (`~/.claude-accounts/<name>/`) with separate credentials, session history, and settings. Shell aliases let you pick an account before Claude Code starts — no `/logout`/`/login` needed.

```bash
python3 scripts/manage-accounts.py add work --alias cwork
python3 scripts/manage-accounts.py add personal --alias cpersonal
python3 scripts/manage-accounts.py list
python3 scripts/manage-accounts.py check
```

The `add` command registers the account, creates the config dir, links its `skills/`, `agents/`, and `commands/` to `~/.claude` (where `./install.sh` installs everything once), and writes shell aliases that launch `claude --dangerously-skip-permissions --chrome --system-prompt="."`. Run `manage-accounts.py link` to repair older accounts.

Know what those flags do before you use the aliases. `--dangerously-skip-permissions` runs every tool call without a permission prompt, so you no longer approve file edits, shell commands, or network calls; only blocking hooks (and a sandbox, if you configured one) can stop one. `--chrome` connects the session to your Chrome browser. `--system-prompt="."` replaces Claude Code's built-in system prompt (see the README's Token-saving mode).

After `add`, log in once per account:

```bash
CLAUDE_CONFIG_DIR=~/.claude-accounts/work claude
# inside Claude Code: /login
```

Reload your shell and use aliases from any terminal: `cwork`, `cpersonal`. See `skills/meta/accounts/SKILL.md` for full reference.
