---
name: writing
description: "Writing: voice creation, voice writing and validation, prose condensing, interface copy cleanup."
user-invocable: true
allowed-tools:
  - Read
  - Write
  - Bash
  - Grep
  - Glob
  - Edit
  - Task
  - Skill
  - Agent
routing:
  not_for: "code comments (use code-quality), drift between existing docs and code (use docs-sync-checker), local documentation MCP servers (use programming), scheduling or calendaring content (use content), code review (use review)"
  triggers:
    - "write article"
    - "blog post"
    - "draft article"
    - "generate content"
    - "write in voice"
    - "voice pipeline"
    - "voice writer"
    - "validate voice"
    - "voice fidelity"
    - "condense"
    - "reduce words"
    - "clarity pass"
    - "information density"
    - "remove prose"
    - "tighten"
    - "clean copy"
    - "interface copy"
    - "microcopy"
    - "empty state copy"
    - "button text"
    - "toast copy"
  category: content
  pairs_with:
    - joy-check
    - content
    - testing
---

# Writing Skill

Read the finished piece as the intended reader. Verify the main claim and whether the next action is clear. Cut anything that obscures either.

| Request | Mode |
|---|---|
| Article, blog post, or other content in a voice profile | Voice Writing |
| Build a voice profile from writing samples | Voice Creation |
| Check a draft against a voice profile | Voice Validation |
| Condense prose or tighten markdown without losing instructions | Load `references/condense.md` |
| Labels, hints, empty states, toasts, confirmations, button text | Load `references/clean-copy.md` |

For emails, memos, translations, and technical docs, no mode is needed. Write directly.

---

## Mode 1: Voice Writing

Load `references/human-pipeline-v3.md` first. It holds the rules and numeric targets for each phase. Artifacts live in `.voice-phase/`, so each phase can run with fresh context.

| Phase | Output | Work |
|---|---|---|
| 1. BRIEF | `.voice-phase/01-brief.md` | Pick the voice profile and 2-3 full-length anchor pieces in the same format. Write a story-first brief of facts only |
| 2. DRAFT | `.voice-phase/02-draft.md` | Read the anchors, the voice skill's hard bans, and the brief. Draft in one sitting |
| 3. SURGERY | `.voice-phase/03-edited-draft.md` | One holistic edit pass, with `references/narrative-patterns.md` for pieces over 500 words |
| 4. WABI-SABI | `.voice-phase/04-wabisabi-draft.md` | Pass the scripts below, then restore roughness that phase 3 over-polished |
| 5. OUTPUT | The post | Add front matter, write the post, run the scripts and the site build again |

Set `VOICE_WRITER_ACTIVE=1` before you write the final post. Record `.voice-pipeline-complete` with `phases_passed: ["BRIEF", "DRAFT", "SURGERY", "WABI-SABI", "OUTPUT"]`; `hooks/pipeline-phase-gate.py` reads it. Then remove `.voice-phase/`.

### Deterministic checks

All modes use these three commands:

```bash
python3 scripts/voice-stylometry.py check --profile skills/voice-{name}/profile.json --draft DRAFT.md
python3 scripts/scan-ai-patterns.py --errors-only DRAFT.md
python3 scripts/scan-negative-framing.py DRAFT.md
```

Fix every real failure and rerun until all three exit 0. Ignore false positives on literal technical nouns and quotes, and say which ones you ignored.

---

## Mode 2: Voice Creation

1. **COLLECT.** Gate: 50+ samples. Mix sources, contexts, and lengths. Keep typos: imperfections are the voice. Do not cherry-pick. Save to `skills/voice-{name}/references/samples/*.md`.
2. **EXTRACT.** Gate: `profile.json` is valid. The bands cover burstiness, punctuation, and contractions. Collect openers, sentence starters, and fingerprints by reading, in phase 3.

   ```bash
   python3 scripts/voice-stylometry.py band \
     --samples skills/voice-{name}/references/samples/*.md > skills/voice-{name}/profile.json
   ```

3. **PATTERN.** Gate: 10+ phrase fingerprints, 3+ thinking patterns, 2 of 4 architectures. Load `references/cv-pattern-identification.md`, then judge each pattern KEEP, FOOTNOTE, or DROP with `references/cv-extraction-validation.md`.
4. **RULE.** Gate: 4+ positive traits, 6+ contrastive aspects, 3+ prohibitions. Load `references/cv-voice-rules-template.md`.
5. **GENERATE.** Gate: SKILL.md has 2000+ lines, 400+ of them samples. Load `references/cv-skill-generation.md`. Create `SKILL.md` and `config.json` in `skills/voice-{name}/`.
6. **VALIDATE.** Gate: all three deterministic checks exit 0 on 3 test pieces (short, medium, long). Also check each piece by hand against the phase 4 prohibitions. If a check flags an imperfection that the samples share, widen the band in `profile.json`; do not change the text. Max 3 iterations. Then run the held-out comparison in `references/cv-triad-eval.md`, with a no-skill baseline, and keep the skill only if it wins.
7. **ITERATE.** Gate: 4 of 5 readers say the same author wrote the real and generated pieces. Load `references/cv-iteration-guide.md`. If it fails, add samples, not rules. Rerun the held-out comparison after each change to the skill. Stop after three rounds without a kept change.

---

## Mode 3: Voice Validation

Max 3 iterations of scan, revise, and rescan.

1. **Identify** the voice profile, the content, and the voice skill's checklist.
2. **Scan.** Run the deterministic checks. Then read for tone, structure, sentences, language, emotion, questions, and metaphors against the voice's rules. For 500+ words, load `references/narrative-patterns.md`. A casual voice fails if the piece could go on LinkedIn without edits. List each violation with its category, the quoted text, and a fix.
3. **Revise** with the smallest change that resolves each violation. Keep the substance.
4. **Verify** by rescanning. After the third failure, output the piece with the open concerns listed.
