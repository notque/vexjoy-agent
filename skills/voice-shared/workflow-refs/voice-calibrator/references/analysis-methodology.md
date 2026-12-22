# Voice analysis methodology

`scripts/voice-stylometry.py band` measures burstiness, punctuation, and contractions. Collect the rest by reading, with the definitions here so that results compare across voices.

- **Prepare text:** remove front matter, code blocks, inline code marks, blockquotes, and URLs. Keep link text.
- **Sentence length:** short 3-10 words, medium 11-20, long 21-30, very long 31+. Count shorter ones as fragments.
- **Openings:** direct fact, question, how or why, story, preamble, or definition. One dominant type makes a distinctive voice; an even mix does not.
- **Transitions:** count per 1000 words. Preferred is over 150% of typical web prose; avoided is under 50%.
- **Active voice:** over 80% marks a direct style.
- **Lists per 1000 words:** rare under 1, moderate 1-3, frequent over 3.
- **Paragraphs per header:** 2-3 is scannable, 8+ is dense prose.
- **Humor:** report "seen in X samples", not a percentage.

A pattern is distinctive when it differs by more than 20% from typical web prose (15-20 words per sentence, 3-4 sentences per paragraph, mixed openings, neutral formality). Rank by consistency across samples, then by size of the difference.

If samples vary widely, report the range and name the outliers. The cause may be topic, purpose, or change over time; consider separate modes. If the style is changing, weight samples from the last 3 months at 100%, 3-12 months at 75%, and older ones at 50%. Weight by word count too.
