# Voice LoRA: fine-tuning a model on one writer's voice

Load before planning a fine-tune that should write like a specific person or
publication. The rules hold for any topic; the scripts run on the Colab lane.
Run the work as a climb: `references/local-model-climb.md` (frozen held-out
set, one change per round, blind keep-or-revert with `model_climb_eval.py`).

## Rules

1. **Train facts in, prose out.** Prompt each training passage with an ordered
   list of what it says (people, events, results, dates, quotes marked as
   quotes); the target is the real passage. A title-only prompt teaches the
   model to invent content, and adding a facts list only at inference does not
   fix it: a model never trained on facts ignores them. (Chakrabarty et al.
   2025, https://arxiv.org/abs/2510.13939: tuned on content descriptions,
   expert readers preferred it to professional writers.)
2. **Fine-tuning teaches style, not facts.** Fitting facts the model does not
   know raises hallucination (Gekhman et al. 2024,
   https://arxiv.org/abs/2405.05904). Supply facts at inference; never ask the
   model for them, and fact-check every name and event in the output.
3. **2 to 3 passes.** Hold out whole pieces (not random passages), measure
   validation loss after each pass, keep the best pass. More passes make
   confident invention more common. Training loss under about 0.2 means
   memorizing.
4. **Mask person names in the loss.** It halves copied names with little loss
   of style (StyleTunedLM, https://arxiv.org/abs/2409.04574).
5. **Train only on the completion**: mask the prompt tokens.
6. **Use the biggest model that fits.** 14B holds a voice better than 7B;
   small models overfit fast and leak names. A 14B QLoRA fits an L4.
7. **Split long pieces** into passages of about 800 words at paragraph
   breaks; prompt later passages as continuations.
8. **Clean the data.** Drop near-empty drafts; list interviews, guest posts,
   and multi-author pieces (other people's words) for the owner to keep or cut.
9. **Next stages, in order of evidence:** preference training (DPO) with the
   writer's real passages preferred over the model's own (DITTO,
   https://arxiv.org/abs/2406.00888; low learning rate, 1 pass, check it did
   not turn formal); a two-stage pipeline where a strong model drafts from the
   facts and the voice model rewrites it.
10. **Evaluate blind, with a fact check** (`scripts/model_climb_eval.py`). Blind pairwise tests (people or Jev)
    of real against generated passages from the same facts; count names and
    events in the output that the facts never mention; keep a few-shot
    frontier-model baseline in every comparison. Loss alone says nothing
    about voice.

## Pipeline

| Step | Script | Notes |
|---|---|---|
| 1. Corpus | `scripts/wp_author_corpus.py --site URL --author ID --out corpus.jsonl` | WordPress; drafts need `{PREFIX}_USER` and `{PREFIX}_APP_PASSWORD` in the environment. Any other source works if it writes `{id, date, title, text}` lines |
| 2. Facts | `scripts/voice_fact_pairs.py --corpus corpus.jsonl --out pairs.jsonl` | Gemini on the signed-in quota via `second_opinion.py`; resumable; rerun to retry pieces that hit a rate limit |
| 3. Train | `colab_job.py scripts/colab_voice_lora.py --gpu L4 ... -- --writer NAME --publication SITE --holdout TITLE ...` | Best pass kept; report holds validation loss per pass and base-vs-adapter openings for held-out pieces with an invented-names count |
| 4. Generate | `colab_job.py scripts/colab_voice_generate.py --gpu L4 ... -- --writer NAME --publication SITE` | Prompts file: `[{"title", "facts"}]`; always give facts |

Cost guide on an L4 (about 2.7 units an hour): a 7B QLoRA on about 120k
tokens for 3 passes takes about 20 minutes; 14B takes about 3 times as long;
loading 14B and generating a few thousand tokens takes about 10 minutes.
