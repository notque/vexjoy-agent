# Google AI Ultra benefits map

Which Ultra benefits an agent can use, and how. Prices and quotas are from
Google's plan page as summarized in late 2026; check the owner's Google One
benefits page for current terms.

## Agent-usable

| Benefit | How an agent reaches it | Typical use |
|---|---|---|
| Gemini CLI quota (the signed-in Ultra limit) | `scripts/second_opinion.py` (`gemini -p`) | All Gemini text work: second opinions, reviews, search, reading files and video |
| Antigravity quota (the owner's working budget) | `agy -p`, only when the user asks | Owner sessions |
| $100/month Cloud and Gemini API credits (20x tier; $40 on 5x) | `scripts/gemini.py` with a key from the credited project | Media generation only (Veo, Lyria, speech, images) |
| Video and image understanding | `second_opinion.py --file` (sign-in) | Review gameplay captures, trailers, mocap, recordings |
| Web search and reading URLs | `second_opinion.py` (sign-in; the CLI searches and fetches) | Current facts with sources |
| Long context and PDFs | `second_opinion.py --file` (sign-in) | Whole doc sets, long logs |
| Veo video generation | `gemini.py video` | Trailer shots, reference motion, mannequin masters |
| Lyria music | `gemini.py music` | Themes, loops, stingers |
| Gemini speech (TTS) | `gemini.py speech` | NPC barks, narration, temp VO |
| Image generation (Nano Banana / Gemini image) | `image-gen` skill, Gemini backend | Sprites, card art, concept art |
| Batch API | `gemini.py batch --use-api-credits`, only when the owner asks | Large independent prompt sets |
| Colab: 2,000 GPU compute units a month, 90-day rollover | `scripts/colab_job.py` (Colab CLI on the gcloud sign-in): `colab-lane.md` | Fine-tunes, video-to-3D motion, open image/audio/3D models, transcription |
| 30 TB Google One storage | Drive (owner tools or a Drive connector) | Archive large media and checkpoints |

Colab and the Cloud credits belong to the plan manager only; family members
share the AI quota and storage but not credits or Colab units.

## Owner-run (no API: prepare inputs, don't automate)

| Benefit | What an agent can hand over |
|---|---|
| Google Flow (25,000 credits a month on 20x) | Shot lists and Veo-ready prompts, reference frames |
| Flow Music | Song briefs, lyrics, section structure |
| Project Genie | World prompts for playable prototypes |
| Photos Photo-to-video and Remix | Which photos and the prompt |
| Gemini Notebook / NotebookLM | Source bundles (PDFs, links) and questions |
| Gmail AI Inbox, Tasks in Gemini, Chrome auto browse | Instructions for the owner to paste |
| Hypothesis Generation | A problem statement and prior-work list |
| US-only Labs perks (Playground, Dreambeans, Earth, TV Create Hub, business calling) | Nothing outside the US |

## Activation checklist for the owner

1. AI Studio: redeem the monthly credits and turn on "Auto apply future
   offers"; create the API key in that project; export it as `GEMINI_API_KEY`
   on each machine that should spend credits.
2. Sign the Gemini CLI in once per machine: `NO_BROWSER=true gemini`, then Sign in with Google.
3. Colab: sign in as the plan manager to use the compute units.
