# Writing Rubric: Joy-Grievance Spectrum

This rubric applies to human-facing content: blog posts, emails, articles, documentation meant to be read by people.

## Joy Framing Rubric

Every paragraph should frame its subject through curiosity, wonder, generosity, or earned satisfaction.

| Dimension | Joy-Centered (PASS) | Grievance-Centered (FAIL) |
|-----------|-------------------|--------------------------|
| **Subject position** | Author as explorer, builder, learner | Author as victim, wronged party, unrecognized genius |
| **Other people** | Fellow travelers, interesting minds, people figuring things out | Opponents, thieves, people who should have done better |
| **Difficult experiences** | Interesting, surprising, made me think differently | Unfair, hurtful, someone should fix this |
| **Uncertainty** | Comfortable, curious, "none of us know" | Anxious, defensive, "I need to prove" |
| **Action framing** | "I decided to", "I realized", "I learned" | "I was forced to", "I had no choice", "they made me" |
| **Closing energy** | Forward-looking, building, sharing, exploring | Cautionary, warning, demanding, lamenting |

## Subtle Patterns (LLM-only detection)

The regex scanner cannot catch these:

- **Defensive disclaimers** ("I'm not accusing anyone", "This isn't about blame"): If the author has to disclaim, the framing is already grievance-adjacent. The disclaimer signals the content that follows is accusatory enough to need a shield. Flag the paragraph and recommend removing both the disclaimer and the accusatory content it shields.
- **Accumulative grievance**: Each paragraph is individually mild, but together they build a case for being wronged. A reader who finishes the piece feeling "that person was wronged" has been led through a prosecution. Flag the accumulation pattern and recommend interspersing observations with what the author learned, built, or found interesting.
- **Passive-aggressive factuality** ("The timeline shows X. The repo was created Y days later. I'll let you draw your own conclusions."): Presenting facts in prosecution order is framing, not neutrality. "I'll let you draw your own conclusions" deputizes the reader as jury. Flag and recommend including facts where relevant to the experience, not as evidence.
- **Reluctant generosity** ("I'm not saying they did anything wrong, BUT..."): The "but" negates the generosity. This is grievance wearing a generous mask. Flag and recommend being generous without qualification, or acknowledging the complexity directly.
- **Performative self-flagellation** ("I was wrong", "I shudder to reread it", "my embarrassing error"): The author performs contrition instead of stating the revised position directly. Self-flagellation is grievance directed inward — it centers the drama of being wrong rather than the insight of seeing more clearly. Flag and recommend stating the current understanding without theatrical regret. "I was wrong" can almost always be replaced by simply stating what's right. The correction is implicit.
- **Mea culpa as structure** (entire pieces organized around "here's how I was wrong"): When an article's primary structure is confession → contrition → redemption, the self-flagellation IS the architecture. Flag and recommend reorganizing around the insight itself, with the earlier position mentioned briefly as context rather than as the dramatic spine.

## Scoring

| Score | Label | Meaning |
|-------|-------|---------|
| 80-100 | **JOY** | Frames through curiosity, generosity, or earned satisfaction |
| 50-79 | **NEUTRAL** | Factual, neither joy nor grievance |
| 30-49 | **CAUTION** | Leans toward grievance but recoverable with reframing |
| 0-29 | **GRIEVANCE** | Frames through accusation, victimhood, or bitterness |

**Pass criteria**: Score >= 60 AND no GRIEVANCE paragraphs.

## Active Curiosity Markers (Score Boosters)

Absence of grievance earns 60-75. To score 80+, content must show ACTIVE curiosity — the writer visibly engaged with figuring something out.

| Marker | Example | Score Boost |
|--------|---------|-------------|
| **Discovery language** | "I wanted to find out", "what I didn't expect", "that surprised me" | +5 |
| **Specific hypothesis** | "I expected X, got Y" with concrete X and Y | +5 |
| **Builder satisfaction** | "I like being able to do that", "this part was satisfying" | +3 |
| **Genuine question** | A question the author clearly doesn't know the answer to (not rhetorical) | +5 |
| **Shared exploration** | "we're all figuring this out", "none of us know yet" (collective curiosity, not individual grievance) | +3 |
| **Surprise admission** | "I was wrong about X" stated flatly, not as self-flagellation | +5 |
| **Next-step energy** | "I want to try X next", "the next thing I'm going to test" | +3 |

### How to apply:
1. Score base paragraph for grievance-absence (0-100 scale)
2. If base score >= 60, scan for active curiosity markers
3. Add marker bonuses (cap at 100)
4. A paragraph with zero markers and zero grievance scores 65 (neutral). It PASSES but doesn't excel.

### The distinction:
- Score 65: "The system uses keyword matching for routing." (neutral fact, no grievance, no curiosity)
- Score 80: "I wanted to see if keyword matching could beat semantic search. It did, and I still don't fully understand why." (discovery + genuine question)
- Score 95: "I ran the test expecting semantic search to win. Keywords won by 15%. I'm going to run it again with different prompts because I don't trust the result yet." (surprise + specific number + next-step energy + genuine uncertainty)

## Topic is not framing

A difficult experience is a fine topic. Failure, confusion, and grief all pass when the framing is right. "The project failed because leadership wouldn't listen" is grievance. "The project failed, and it changed how I understand what makes a team work" passes. Joy means engagement and curiosity, not happiness. A reframe keeps every fact and changes only the framing.
