# Pattern identification

For Voice Creation phase 3. Read all the samples. Support every finding with exact quotes.

## Sentence level

- **Phrase fingerprints (10+):** recurring openers, closers, filler, hedges, and emphasis phrases, with 2-3 quotes each. Readers use these to confirm identity.
- **Thinking patterns (3+):** how the person reasons. Examples: concede then assert, hypothesis then experiment, explain the system, argue from experience, lead with a question, argue by analogy.
- **Response length:** the percentage that is 1 sentence, 2-3, 4-6, and longer. Most people write short replies most of the time, and models default to medium or long.
- **Natural typos (5+):** record each with its correct spelling, and keep it as a voice marker.
- **Wabi-sabi markers:** which imperfections are the voice. Check comma-chained run-ons, fragments, loose punctuation, mid-sentence corrections, and tangents.

## Architectures

These are moves across sentences and paragraphs. Models erase them first, because they default to claim, evidence, hedged conclusion. State each with counts: "In {N} of {M} samples, evidence comes first and the conclusion last."

| Architecture | Record |
|---|---|
| Argument | Inductive, deductive, or mixed; where the main claim sits; whether stakes rise; whether the ending restates or transforms the opening |
| Concession | Shape (short admission then pivot, long qualification then reversal, or none); pivot words; position |
| Analogy | Source domains; where analogies appear; how often; domains the writer never uses |
| Bookend | Opening move; closing move; whether the closing answers the opening |

The gate needs 2 of 4. Tweet-only writers may have no argument or bookend architecture. Omit what the samples do not show.
