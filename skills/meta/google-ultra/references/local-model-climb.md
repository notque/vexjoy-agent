# Hill-climbing a local model

Load before any fine-tune whose goal is quality or taste: a writing voice, a
domain assistant, a classifier we run ourselves. Read the `building-with-jev`
skill's `references/hill-climbing.md` first; this page applies that method to
training runs. Task-specific rules live beside it (`references/voice-lora.md`
for writing voices).

## Set up once per climb

1. **Freeze the eval set.** Hold out whole pieces (not random passages) before
   the first run, and never train on them for the rest of the climb. Same
   prompts, same seed, same decoding settings every round.
2. **Write the ladder.** 3 to 5 levels of observable signals for the goal
   (`model_climb_eval.py` carries a writing-voice ladder). The real thing
   (the writer's own held-out text, a correct label) must land on the top
   level: when it does not, the ladder or the references are wrong, and no
   round counts until they are fixed.
3. **Get owner anchors.** The owner rates 2 or 3 outputs once ("this real
   piece is 10, this base output is 2"). Put those ratings into the ladder's
   signals, and recheck them when the owner disagrees with a verdict.
4. **Run the baselines.** Base model zero-shot, base model with a few real
   examples in the prompt, and a frontier model with the same examples (the
   ceiling to beat). A fine-tune that loses to few-shot prompting is not worth
   serving.
5. **Pick a ledger path** with the run data (not in a skill). Every round
   appends one line.

## One round

1. **Change one thing.** Data format, passes, rank, learning rate, base model
   size, masking, data cleaning, a preference stage. Two changes at once
   leave you unable to tell which helped.
2. **Train and sample** the held-out prompts with the job script; the run
   report holds base and adapter outputs for each held-out piece.
3. **Judge:** `scripts/model_climb_eval.py --kept OLD --candidate NEW --ledger
   PATH --label "what changed"`. Blind, both orders, per piece; code measures
   invented names, copied 8-word runs, and length; Jev judges voice, opening,
   added facts, and ladder level. About 3 requests and 7k tokens per piece;
   `--dry-run` prints the measured numbers and request count without calling
   Jev.
4. **Keep or revert** by the bar: voice win at least 0.6, invented names and
   added facts no worse, real text at the top. Log both outcomes: a revert is
   progress.
5. **Next change.** After two rounds with nothing kept, change structure
   (data format, base model, a new stage), not knobs.

## Order of changes to try

Highest expected payoff first:

1. Data format that matches use (facts in, prose out for writing; the real
   input format for a classifier).
2. Data cleaning: drop other people's words, near-empty items, duplicates.
3. Base model size: the largest that fits the GPU.
4. Passes and checkpoint choice by validation loss.
5. Loss masking (prompt tokens; names for a voice).
6. A preference stage (DPO) against the model's own outputs.
7. Rank, learning rate, and other knobs, last.

## Report each round

The ledger line, plus: ladder level before and after with probabilities, the
measured numbers, keep or revert, units spent, and the next change.
