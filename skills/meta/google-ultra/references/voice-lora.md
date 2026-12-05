# Voice LoRA: fine-tuning a model on one writer's voice

Lessons from our runs (Dec 2026, about 97k words from one writer, Qwen2.5 7B and
14B, QLoRA on a Colab L4) and from published work. Load before planning a
voice fine-tune.

## What our runs showed

| Run | Result |
|---|---|
| 7B, 3 passes, title → article | Dropped the assistant style (markdown, "Hello, fans!"); warmer, first person; openings vague; facts invented |
| 14B, 5 passes, title → article | Loss 2.36 → 1.61; voice closer, vivid images; still invented wrestlers, events, history, and quotes |
| 14B, facts list in the prompt at inference only | Ignored most supplied facts and still added false ones: a model trained on titles never learned to use a facts list |
| Both | No copying: 0% 8-word overlap with the training article on the same topic |

## Rules

1. **Train facts in, prose out.** Prompt each training passage with an ordered
   list of what it says (people, events, results, dates, quotes marked as
   quotes), written by a strong model; the target is the real passage. A
   title-only prompt teaches the model to invent content. (Chakrabarty et al.
   2025: fine-tuned on content descriptions, expert readers preferred it to
   professional writers; https://arxiv.org/abs/2510.13939)
2. **Fine-tuning teaches style, not facts.** Fitting facts the model does not
   know raises hallucination (Gekhman et al. 2024,
   https://arxiv.org/abs/2405.05904). Supply facts at inference; never ask the
   model for them.
3. **2 to 3 passes, not 5.** Hold out whole articles, measure validation loss
   each pass, and keep the best checkpoint. Training loss under about 0.2 means
   memorizing.
4. **Mask person names in the loss.** Halved copied names in StyleTunedLM
   (https://arxiv.org/abs/2409.04574) with little loss of style.
5. **Train only on the completion**: mask the prompt tokens.
6. **14B beats 7B** for voice; small models overfit fast and leak names.
7. **Next stages, in order of evidence:** preference training (DPO) with the
   writer's real passages preferred over the model's own (DITTO,
   https://arxiv.org/abs/2406.00888; low learning rate, 1 pass, check it did
   not turn formal), and a two-stage pipeline where a strong model drafts the
   facts and the voice model rewrites it.
8. **Evaluate blind, with a fact check.** Blind pairwise tests (people or Jev)
   of real against generated passages for the same facts; count names and
   events in the output that are not in the supplied facts; keep a few-shot
   frontier-model baseline in every comparison. Loss alone says nothing about
   voice.
9. **Know the data.** Interviews and multi-author posts carry other voices;
   list them for the owner rather than dropping them silently.

## Pipeline

`colab_job.py` runs the training and generation jobs; facts for training
passages come from `second_opinion.py` (the signed-in Gemini quota), several
calls in parallel.
