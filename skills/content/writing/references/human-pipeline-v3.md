# Human pipeline v3.1

The rules for Voice Writing in `SKILL.md`. Five phases replaced an older 13-phase version after order-swapped blind A/B tests.

## What the tests showed

| Finding | Rule that follows |
|---|---|
| Separating facts from style stopped changelog-style drafts | Phase 1 writes a facts-only brief |
| Metrics from short comments made bad targets for long posts | Use anchors in the same format, never short snippets |
| A paragraph cap of 3 sentences removed every 4+ sentence paragraph; real posts have 29-48% | Paragraph length follows the format |
| Four to six editing gates in a row polished the voice away and left one-sentence stubs | One holistic edit pass |
| A separate joy score produced fake cheer | The framing check sits inside phase 3 |
| A late anti-AI pass invented comma splices to look human | Phase 4 protects real roughness and bans fake flaws |
| The first 5-phase version won on enjoyment but lost on voice: 18.9-word mean sentences, `, [verb]-ing` chains, 9 numbers in one sentence, few contractions | `voice-stylometry.py` now checks each of these |

## The phases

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
   - **Format-natural paragraph breathing (BOTH halves):** mix **30–50%** relaxed 4–6 sentence story/explanation paragraphs with 2–3 sentence paragraphs **and 4–6 natural 1-sentence pivots**.
   - **Crisp spoken sentence length (target 10–13 words mean):** Deliver facts and numbers in plain, short standalone sentences instead of chaining clauses with `, [verb]-ing` participial appends (`", burning..."`, `", dropping..."`, `", failing open..."`). Keep at most 3–4 numbers in any single sentence—split dense telemetry across sentences like a person talking.
   - **Subject-first spoken cadence:** Lead sentences with real actors (`I`, `Claude`, `The router`, `Unit tests`) rather than stacking fronted prepositional/participial comma openers (`"In October, ..."`, `"Across 28 runs, ..."` — stay well under 10%).
   - **Spoken contraction density (`>= 2.0` opportunities / 100 words, ~75–85% contracted):** Write in natural conversational syntax (`I've`, `didn't`, `can't`, `won't`, `doesn't`, `it's`, `that's`) instead of formal third-person spec clauses; avoid stiff uncontracted negatives (`cannot`, `will not`, `does not`) unless deliberately stressed.
   - **Wabi-Sabi from sentence one:** Keep genuine spoken turns, mild digressions, casual phrasing, and honest roughness as you write. Avoid copywriter quips (`"Every piece had an alibi"`, `"Nobody sits down on a Tuesday..."`) and internal trivia (`"mode-0600 receipt"`).

### Phase 3: NARRATIVE & VOICE SURGERY (`.voice-phase/03-edited-draft.md`)

**One** fresh-eyes human editor pass (not 5 conflicting micro-gates). Read `.voice-phase/02-draft.md` aloud from top to bottom and check five things together:

1. **Opening pull**: Does paragraph 1 drop straight into the sharpest lived detail without blog-index throat-clearing or workshopped copywriter quips?
2. **Narrative flow (`references/narrative-patterns.md`)**: Check the 13 narrative signals (peaks and valleys, secondary thread, reader acknowledged, real actors getting stuck, no unexplained forward references, no `"I [past verb]"` drumbeats, no repeated `"Short thesis. Dense while-clause."` openers).
3. **Concrete clarity without telemetry cram**: Replace vague euphemisms (`"reading-size cutoff"`, `"almost always right"`) with the real plain phrase (`"10 files or 50 KB"`), while breaking any sentence with 5+ numbers or `, [verb]-ing` chains into clean standalone sentences.
4. **Honest framing**: Ensure the piece celebrates figuring things out rather than grievance, without sanding off real bluntness or inserting performative `"I felt relieved..."` similes.
5. **Human ending**: End on a candid thought, honest doubt, practical observation, or plain stop—never a summary, opening callback, aphoristic button, or Jira sprint-status update.

**Hard ceiling:** One holistic pass. Leave passages alone if they already sound like a human talking.

### Phase 4: WABI-SABI & DETERMINISTIC GUARD (`.voice-phase/04-wabisabi-draft.md`)

1. **Deterministic gate**:
   - Run the three commands in `SKILL.md` ("Deterministic checks") on the draft. `voice-stylometry.py` enforces: burstiness band, **mean sentence length**, punctuation profile (em-dashes, semicolons, parentheticals), contraction rate floor, **contraction opportunity density**, curly quotes, corrective antithesis, temporal openers, uniform paragraphs, **long-form paragraph breathing (4+ sentence blocks AND 1-sentence pivots)**, **fronted comma openers**, **trailing `, [verb]-ing` participial chains**, **telemetry-cram sentences**, **numeric-dense paragraphs (`>= 10` numbers)**, **bold-lead-in lists**, and **inline-code inventory cram (`>= 7` backtick spans in one sentence)**.
2. **Diff against raw draft (Anti-Over-Polish Audit)**:
   - Compare `.voice-phase/02-draft.md` against `.voice-phase/03-edited-draft.md`.
   - Restore any natural 4–6 sentence story breath, candid aside, or rough spoken phrasing that Phase 3 accidentally over-smoothed or chopped into an orphaned 1-sentence stub.
   - Strip any remaining LLM structural tells: negation-contrast pivots (`"It's not X. It's Y."`, `"I didn't X because Y. I X because Z."`), aphoristic section closers, stacked 3-beat fragments, or performed honesty signposts.
3. **Organic Wabi-Sabi Rule (HARD)**:
   - **Preserve** genuine human roughness, uneven paragraph shapes, relaxed thinking aloud, candid uncertainty, and imperfect spoken phrasing.
   - **Never manufacture** fake typos, fake grammar errors, or artificial comma splices just to look imperfect—readers spot performed sloppiness immediately.

### Phase 5: OUTPUT & VERIFY

1. Add the target site's front matter and write the final post.
2. Run the three checks again, and the site build (for example, `hugo --minify` to a temp directory).
3. Record completion and clean up as `SKILL.md` describes.
