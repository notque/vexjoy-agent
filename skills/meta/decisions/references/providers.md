# Decisions providers: Jev or Gemini

Owner, 2026-12-07: "make sure our jev stuff becomes generic as "decisions" and you can use gemini or jev"; "when it's working i want the d skill and building with decisions and all of it to default to gemini decisions".

Two services answer the same Noul, Choice, and Score questions: TypeSafe's Jev and Google's Gemini Decisions API (`gemini-decision-1`). Write questions in the Jev shape this skill teaches. `scripts/decisions.py` sends them to either service and returns the Jev response shape.

## Pick a provider

| `DECISIONS_PROVIDER` | Answers | Key |
|---|---|---|
| `auto` (default) | Gemini when its key is set, else Jev; Box questions always go to Jev | Gemini key, then Jev keys |
| `jev` | Jev through `jev_transport` (Gateway or direct) | `AI_GATEWAY_API_KEY` or `TYPESAFE_API_KEY` |
| `gemini` | Gemini through `scripts/decisions_gemini.py` | `DECISIONS_GEMINI_API_KEY`, else `GEMINI_API_KEY`, else `GOOGLE_API_KEY` |

- New code: call `decisions.evaluate_packed(state, questions, timeout=..., provider=None)`. It raises `decisions.DecisionsError` with `provider` and `source` set.
- Existing code: `jev_transport.evaluate`, `evaluate_packed`, and `available` honor `DECISIONS_PROVIDER` too, so a caller switches with the env var alone. A Gemini failure raises `JevTransportError` with source `gemini:<class>`.
- Jev-only: Box questions, `jev-size-probe.py` (it measures Jev itself), and the `jev-browser-*` scripts, which still call the Jev API directly. `/d` routing (`jev-route.py`), `jev-compact.py`, `jev_harness`, `grill-jev`, `taste-judge`, and `jev-design` follow the provider.
- `JevImage` objects and `{img:name}` placeholders work on Gemini too: each image is sent as a block labelled `image_1`, `image_2`, ..., and references in state and questions are rewritten to that label.
- An explicit provider never falls back to the other one. Read `_meta.provider` and `_meta.is_jev` before reporting an answer as Jev's.
- Check the choice: `python3 scripts/decisions.py [--provider gemini]` prints the provider and the reason. Add `--live` to send one fixed toy request (no repo content) and print the answers.
- Cross-check: `decisions.second_opinion(state, questions, timeout=...)` asks both and returns `{"jev": ..., "gemini": ...}`, never merged.

## Video, audio, PDF, and images (Gemini only)

Checked live 2026-12-07: a 6-second synthetic clip at `low` cost 666 input tokens. Gemini answered "red square moves" 0.89, "person on screen" 0.13, and the direction Choice `left_to_right` at 0.98. A static clip got "moves" 0.19, so it reads motion, not just frames.

Gemini judges a whole clip in one request, so a quality question can cover motion (cloth swing, timing, clipping) that still frames miss.

```python
from decisions import Media, evaluate_packed

result = evaluate_packed(
    {"move": "turnbuckle climb", "garment": "satin robe"},
    {"robe_motion": {"type": "score", "instructions": "How naturally does the robe in `nedo_take` move?",
                     "criteria": ["stiff or floaty", "acceptable", "moves like heavy satin"]}},
    timeout=300,
    provider="gemini",
    media=[Media("renders/nedo_take.mp4", "nedo_take", resolution="low")],
)
```

- Name each media block by its label in the question text. Questions are text only and cannot attach media.
- Local files up to 20 MB in total go inline. Bigger files go through the Files API (resumable upload, wait for `ACTIVE`), and are deleted after the call. Google also deletes them after 48 hours. Max 2 GB per file.
- Public HTTPS URLs are passed as-is (15 MB max per URL). YouTube and `gs://` URLs are refused by Google.
- Types: mp4, mpeg, mov, avi, webm, wmv, flv, 3gp; png, jpeg, webp, heic, heif, gif, bmp, tiff; wav, mp3, aiff, aac, ogg, flac; pdf.
- Cost: video is about 300 tokens per second at default resolution and about 100 at `low`, plus 32 per second for audio (1 frame per second). A 60-second clip at `low` is about 8k tokens, $0.0008 on the paid tier. The run budget counts this estimate; `usage` holds the real count.
- Media bytes are not redacted. Never send recordings or screenshots that show secrets, terminals, or personal data.
- Jev refuses `media=` (source `media_unsupported`); for images on Jev, use `JevImage`.
- Command line: `python3 scripts/decisions.py --provider gemini --media take3=renders/take3.mp4 --resolution low --noul "Does the robe pass through the arm in take3?" --score "How natural is the cloth?|stiff|ok|natural"`.

## What the translation changes

| Jev request | Gemini request |
|---|---|
| `state` (any JSON) | `input`: the state as JSON text, so `inspect` and `compare` paths still resolve by name |
| instruction object | labeled text lines; `inspect` and `compare` become "Look at these input fields" and "Compare these input fields side by side" |
| Noul `criteria.true` / `false` objects | `true_description` / `false_description` strings |
| Choice and Score criteria objects | one description string per option or level |
| `report_when`, `report_choices` | dropped (local-only) |
| key outside `[A-Za-z0-9_-]{1,64}` | renamed on the wire, mapped back in `answers` |

## How answers differ

- Noul: `noul` in [0.01, 0.99]. Gemini's `confidence` is only `max(p, 1-p)`, so it is dropped, matching Jev.
- Choice and Score keep `confidence`, but Gemini defines it as the probability that the top answer is correct. `_meta.confidence_semantics` says so. Never reuse a threshold tuned on Jev: retune on Gemini answers.
- Score: `score` uses 0-based level numbers, like Jev (checked live 2026-12-07: `legend` keys `0`..`n-1`). The rebase code stays as a guard.
- Choice ties go to the alphabetically first option key on Gemini.
- Gemini questions are independent and cannot see each other, as on Jev.

## Limits and cost (docs read 2026-12-07)

| | Jev | Gemini Decision 1 |
|---|---|---|
| Context | 64k tokens per request; we split at 3.5k | 262,144 tokens; one request, no split |
| Questions per request | split by size | 1 to 1,000 |
| Input price | $0.042 per 1M tokens | free tier; paid $0.10 per 1M tokens |
| Free-tier data use | not trained on requests | free-tier inputs may be used to improve Google products and read by human reviewers; paid tier is not |
| Rate limit (free / tier 1) | 1,200 RPM | 200 RPM, 10k RPD / 1,500 RPM, 50k RPD |
| Images, video, audio, PDF | images (direct API) and Box | all four through `media=`; no Box |

Send only scrubbed state on the free tier. Redaction (`jev_redact`), the run budget (`JEV_MAX_RUN_TOKENS`), and call telemetry apply to both providers. Gemini calls log as script `decisions_gemini.py` in the Jev call log; the cost report prices them at Jev rates.

## Gemini setup and errors

- Endpoint: `POST https://generativelanguage.googleapis.com/v1beta/decisions`, header `x-goog-api-key`. Docs: [Gemini Decisions API guide](https://aistudio.google.com/docs/decisions-api).
- Put the AI Studio key in `~/.env` as `DECISIONS_GEMINI_API_KEY`. The Gemini CLI ignores that name, so `GEMINI_API_KEY` can stay unset and the CLI keeps its Google login. Create keys on the [AI Studio API keys page](https://aistudio.google.com/apikey). `403 PERMISSION_DENIED` (reason `ACCESS_DENIED`) on every Gemini endpoint, even `GET /v1beta/models`, is what a reached **spend cap** returns (seen 2026-12-07; the docs say 402, which we never got). Raise the cap in AI Studio above this month's spend; the 403 lasted over an hour after the raise before calls succeeded. Other causes with the same error: a project-level block or an unpaid billing account. Check the key's project and billing status on that page.
- Billing: the key's Cloud project links to a Cloud Billing account. Google Developer Program credits apply only to a paid Gemini key, and a prepay account needs a balance above $0 first.
- Retries: 429, 500, and 503, up to 3 attempts with backoff. Any other status fails fast. Safety blocks come back as 400.
