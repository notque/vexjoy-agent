# Human Pipeline v3.1 (5-Phase, Wabi-Sabi-First, Deterministic-Guarded)

Streamlined replacement for the legacy 13-phase Voice Writing pipeline. Evolved from empirical evaluation of 18 VexJoy posts and two blind order-swapped A/B rounds (`v1→v2→v3→v3.1`).

> **v3 → v3.1 Blind A/B Upgrade Note:** In the order-swapped blind A/B test (`1.000` consistency, `0.500` position bias), 5-phase `v3` beat 13-phase `v2` decisively on Reader Enjoyment (`+13.5`) and Skeptical AI-Detector/Wabi-Sabi (`+26.5`), but lost Voice Triad (`-13.5`) because `v3` drifted to `18.9w` mean sentences via `, [verb]-ing` participial chains, crammed up to 9 numbers into single sentences, dropped contraction density to `0.97 / 100w`, and left only 1 single-sentence pivot. **v3.1** locks all six of those signals into deterministic `voice-stylometry.py` gates so the writer gets `v3`'s narrative flow AND the author's crisp spoken sentence cadence.

## Why v3 Replaces the 13-Phase Pipeline

| Legacy 13-Phase Component | Empirical Outcome | v3 Decision |
|---|---|---|
| `LOAD` + `GROUND` | Highest value: separating verified substance from style stopped changelog dumps (+6 pts v1→v2). | **KEEP & UPGRADE** into **Phase 1: BRIEF & ANCHORS**, adding 2–3 full-length same-format human anchor pieces. |
| `STATS-CHECKPOINT` | Harmful: copied short-form HN-comment metrics (`avg_paragraph_sentences: 1.7`) as long-form blog targets. | **CUT.** Mechanical floors belong in deterministic checks at Phase 4, not writer quotas. |
| `GENERATE` | Strong when immersed in real anchor essays; stiff when handcuffed to 20 numeric rules. | **KEEP & UPGRADE** into **Phase 2: IMMERSED DRAFT** with format-natural paragraph freedom (1–7 sentences). |
| `HOOK-GATE` + `VALIDATE` + `REFINE` + `CLOSE-GATE` | Running 4–6 sequential micro-editors sanded prose into shiny editorial plastic, left orphaned 1-sentence stubs, and created `"I [verb]"` drumbeats. | **CONSOLIDATE** into **Phase 3: NARRATIVE & VOICE SURGERY** — one holistic fresh-eyes human editor pass. |
| `VARIETY-GATE` (`<= 3 sentences/para`, `stdev >= 8.0`) | Actively harmful: forced `0%` 4+ sentence paragraphs (vs. 29–48% in real human posts), split unified jokes in half, and caused sawtooth rhythm. | **CUT.** Replaced by format-matched paragraph freedom + deterministic `voice-stylometry.py` burstiness band. |
| `JOY-CHECK` (standalone scoring gate) | Encouraged overly chipper, tidy problem→fix optimism and fake `"I felt relieved..."` similes. | **DOWNGRADE** to deterministic `scan-negative-framing.py` guard + framing check inside Phase 3. |
| `ANTI-AI` (late-stage pass) | Caught real tells, but running after 4 other passes led to over-polishing and even manufactured comma splices to fake wabi-sabi. | **TRANSFORM** into **Phase 4: WABI-SABI & DETERMINISTIC GUARD** — protects organic roughness, undoes over-polishing, and bans fake/manufactured imperfections. |
| `OUTPUT` + `CLEANUP` | Clean mechanical packaging. | **KEEP** as **Phase 5: OUTPUT & VERIFY**. |

---

## The 5 Phases

Artifacts live in `.voice-phase/` so each phase runs with fresh context rather than grading its own homework.

### Phase 1: BRIEF & ANCHORS (`.voice-phase/01-brief.md`)

1. **Select 2–3 real same-format anchor pieces** by the author (for a blog post, choose 2–3 of the author's most authentic published blog posts—never short-form HN/social snippets alone).
2. **Extract a story-first substance brief** from primary sources/notes:
   - **Core arc**: what annoyed or surprised the author, what actually happened, where the author got stuck or guessed wrong, and what ended up working.
   - **Conversational specifics (NOT changelog dumps)**: keep vivid, load-bearing concrete details (`19 hooks on one Edit`, `10 files or 50 KB`, `146 vs 178`), cut raw commit SHAs, `git diff --stat` line totals, and internal audit filenames unless the story specifically needs one.
   - **One productive aside / secondary thread**: real essays meander briefly and come back.
   - **Blunt human moments**: note real frustration, surprise, or skepticism honestly—do not sanitize every bump into tidy builder cheerfulness.
   - **Open tension**: identify at least one honest question that remains unanswered at the end.

### Phase 2: IMMERSED DRAFT (`.voice-phase/02-draft.md`)

1. Read the **2–3 full-length anchor pieces**, the target voice profile's **Corrections / hard bans**, and `.voice-phase/01-brief.md`.
2. Write the complete draft **in one natural sitting**, as if explaining the story to a sharp peer over coffee:
   - **Format-natural paragraph breathing (BOTH halves):** mix **30–50%** relaxed 4–6 sentence story/explanation paragraphs with 2–3 sentence paragraphs **and 4–6 natural 1-sentence pivots** (never 0% 4+ sentence paragraphs like legacy v2, and never a uniform brick with only 1 short beat like v3).
   - **Crisp spoken sentence length (target 10–13 words mean):** Deliver facts and numbers in plain, short standalone sentences instead of chaining clauses with `, [verb]-ing` participial appends (`", burning..."`, `", dropping..."`, `", failing open..."`). Keep at most 3–4 numbers in any single sentence—split dense telemetry across sentences like a person talking.
   - **Subject-first spoken cadence:** Lead sentences with real actors (`I`, `Claude`, `The router`, `Unit tests`) rather than stacking fronted prepositional/participial comma openers (`"In October, ..."`, `"Across 28 runs, ..."` — stay well under 10%).
   - **Spoken contraction density (`>= 2.0` opportunities / 100 words, ~75–85% contracted):** Write in natural conversational syntax (`I've`, `didn't`, `can't`, `won't`, `doesn't`, `it's`, `that's`) instead of formal third-person spec clauses; avoid stiff uncontracted negatives (`cannot`, `will not`, `does not`) unless deliberately stressed.
   - **Wabi-Sabi from sentence one:** Keep genuine spoken turns, mild digressions, casual phrasing, and honest roughness as you write. Avoid copywriter quips (`"Every piece had an alibi"`, `"Nobody sits down on a Tuesday..."`) and internal trivia (`"mode-0600 receipt"`).

### Phase 3: NARRATIVE & VOICE SURGERY (`.voice-phase/03-edited-draft.md`)

**One** fresh-eyes human editor pass (not 5 conflicting micro-gates). Read `.voice-phase/02-draft.md` aloud from top to bottom and check five things together:

1. **Opening pull**: Does paragraph 1 drop straight into the sharpest lived detail without blog-index throat-clearing or workshopped copywriter quips?
2. **Narrative flow (`references/narrative-patterns.md`)**: Check StoryScope's 13 narrative signals (peaks and valleys, secondary thread, reader acknowledged, real actors getting stuck, no unexplained forward references, no `"I [past verb]"` drumbeats, no repeated `"Short thesis. Dense while-clause."` openers).
3. **Concrete clarity without telemetry cram**: Replace vague euphemisms (`"reading-size cutoff"`, `"almost always right"`) with the real plain phrase (`"10 files or 50 KB"`), while breaking any sentence with 5+ numbers or `, [verb]-ing` chains into clean standalone sentences.
4. **Honest framing**: Ensure the piece celebrates figuring things out rather than grievance, without sanding off real bluntness or inserting performative `"I felt relieved..."` similes.
5. **Human ending**: End on a candid thought, honest doubt, practical observation, or plain stop—never a summary, opening callback, aphoristic button, or Jira sprint-status update.

**Hard ceiling:** One holistic pass. Leave passages alone if they already sound like a human talking.

### Phase 4: WABI-SABI & DETERMINISTIC GUARD (`.voice-phase/04-wabisabi-draft.md`)

Wabi-sabi is non-negotiable, and everything that can be deterministic is enforced in Python.

1. **Deterministic mechanical gate (ALL checks in `voice-stylometry.py`, `scan-ai-patterns.py`, `scan-negative-framing.py`)**:
   - `python3 ~/.claude/scripts/voice-stylometry.py check --profile <profile.json> --draft .voice-phase/03-edited-draft.md`
     Enforces: burstiness band, **mean sentence length**, punctuation profile (em-dashes, semicolons, parentheticals), contraction rate floor, **contraction opportunity density**, curly quotes, corrective antithesis, temporal openers, uniform paragraphs, **long-form paragraph breathing (4+ sentence blocks AND 1-sentence pivots)**, **fronted comma openers**, **trailing `, [verb]-ing` participial chains**, **telemetry-cram sentences**, **numeric-dense paragraphs (`>= 10` numbers)**, **bold-lead-in lists**, and **inline-code inventory cram (`>= 7` backtick spans in one sentence)**.
   - `python3 ~/.claude/scripts/scan-ai-patterns.py .voice-phase/03-edited-draft.md`
   - `python3 ~/.claude/scripts/scan-negative-framing.py .voice-phase/03-edited-draft.md`
   Fix every true mechanical failure (re-run until `voice-stylometry.py` exits 0!). Ignore documented false positives on literal technical nouns or quotes.
2. **Diff against raw draft (Anti-Over-Polish Audit)**:
   - Compare `.voice-phase/02-draft.md` against `.voice-phase/03-edited-draft.md`.
   - Restore any natural 4–6 sentence story breath, candid aside, or rough spoken phrasing that Phase 3 accidentally over-smoothed or chopped into an orphaned 1-sentence stub.
   - Strip any remaining LLM structural tells: negation-contrast pivots (`"It's not X. It's Y."`, `"I didn't X because Y. I X because Z."`), aphoristic section closers, stacked 3-beat fragments, or performed honesty signposts.
3. **Organic Wabi-Sabi Rule (HARD)**:
   - **Preserve** genuine human roughness, uneven paragraph shapes, relaxed thinking aloud, candid uncertainty, and imperfect spoken phrasing.
   - **Never manufacture** fake typos, fake grammar errors, or artificial comma splices just to look imperfect—readers spot performed sloppiness immediately.

### Phase 5: OUTPUT & VERIFY

1. Apply target site frontmatter and write the final post.
2. Re-run `voice-stylometry.py`, `scan-ai-patterns.py`, `scan-negative-framing.py`, and the site build check (e.g. `hugo --minify` to a temp destination).
3. Record pipeline completion metadata and clean up `.voice-phase/`.
