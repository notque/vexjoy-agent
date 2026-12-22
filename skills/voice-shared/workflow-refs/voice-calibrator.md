---
description: "Analyze writing samples and extract voice patterns for profiles."
user-invocable: false
allowed-tools:
  - Read
  - Write
  - Bash
  - Grep
  - Glob
  - Edit
  - Task
  - Skill
routing:
  triggers:
    - voice calibrate
    - calibrate voice
    - voice profile
    - voice analysis
    - voice refine
  pairs_with:
    - writing
  complexity: Medium
  category: content
---

# Voice calibrator

The `writing` skill's Voice Creation mode holds the workflow, gates, and commands. This file holds the rules for what a calibrated voice skill must contain.

## Samples come first

The samples are the skill. Rules are secondary. Versions 7 to 9 of one voice used 3-10 samples plus good rules and failed authorship matching. Version 10 had 100+ samples sorted by pattern and passed.

- Collect 50-100+ samples with mixed lengths and contexts (technical, casual, disagreement). Comment history is the most valuable source, because it is casual.
- If you get only 3-5, stop and ask for more. Suggest an export of Reddit or HN comments.
- Name files by source: `reddit-samples-YYYY-MM-DD.md`, `hn-samples-YYYY-MM-DD.md`, `blog-samples.md`.
- If all samples share a topic or period, warn that the profile may be biased.

In SKILL.md, put the samples before the rules, under `## Phase 1: Voice Grounding (Read Before Writing)`, as the longest section: 10+ each for short, medium, and long, and 5+ each for mistakes, limits, disagreement, and technical explanation. Readers notice when a piece has the ideas but not the execution style, and style comes from samples.

## Authenticity markers

Teach these in each voice skill, about 300 lines in all. Keep only those the samples support.

| Marker | Example |
|---|---|
| Incomplete work admitted | "I haven't yet built the X feature" |
| Tangent about tools or process | "I built a custom tool for that" |
| Assumed shared context | "(that Rob Pike)" |
| Iteration history | "The first was X, but that missed Y" |
| Discovery mid-thought | "new to me, suggested by Claude" |
| Unhedged opinion | "I think this is wrong" |
| Playful or subversive notes | Personality in unexpected places |
| Specific artifacts | Real commits, commands, dependencies |
| Visible self-correction | "At first I thought... but then I realized" |
| Raw emotion | Strong quotes left unsoftened |
| Dead ends admitted | "nothing of real value came about from" |
| Soft future plans | "likely tomorrow but we will see" |
| Metaphor as framing | Frames an idea instead of explaining it |
| Contrast pairs in specs | "Not X: Y" for technical alternatives only |
| Hypothesis and experiment | Uncertainty stated up front |
| Casual closers | Almost throwaway last lines |

## Anti-essay patterns

| Pattern | Bad | Better |
|---|---|---|
| Rhetorical pivot | "It's not a caching problem. It's a consistency problem." | "The real issue is consistency." |
| Hedging | "One might argue that...", "It's worth noting that..." | "I think this is wrong because..." |
| Exhaustive coverage | "First, you could try X. However... Second..." | "I use X for this. Some people prefer Y." |
| Perfect resolution | "After weeks, I finally realized the core issue was..." | "I still haven't fully solved this, but I think..." |
| Wall of text | 5+ sentences with no natural break, in chat and comments | Break where the writer pauses |
| Absolute advice | "You should always validate input." | "I always validate input first, though sometimes you can skip it if..." |

Also flag editorial flourishes, softened quotes, and passive voice in personal narrative.

## Refine an existing voice

Change one metric in `profile.json`, update the matching SKILL.md section, and run the checks again.

| Request | Change |
|---|---|
| Shorter sentences | Lower the mean sentence length target by 20% |
| Fewer lists | Set list usage to rare |
| More direct openings | Raise the share of direct statements |
| Less formal | Raise contraction and fragment rates |

To show the effect, generate one piece without the voice and one with it on the same topic, and list the specific differences.
