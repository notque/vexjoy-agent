# Decisions providers: Gemini first, Jev second

Decisions is provider-neutral: Gemini Decisions or Jev answers. Every skill, `/d`, and the grill default to Gemini first; skills once named for Jev now live under decisions and support both.

Two services answer the same Noul, Choice, and Score questions: TypeSafe's Jev and Google's Gemini Decisions API (`gemini-decision-2`, default). Write questions in the Jev shape this skill teaches. `scripts/decisions.py` sends them to either service and returns the Jev response shape.

## Pick a provider

| `DECISIONS_PROVIDER` | Answers | Key |
|---|---|---|
| `auto` (default) | Gemini when its key is set, else Jev; Box questions always go to Jev; a Gemini provider failure retries once on Jev | Gemini key, then Jev keys |
| `jev` | Jev through `jev_transport` (Gateway or direct) | `AI_GATEWAY_API_KEY` or `TYPESAFE_API_KEY` |
| `gemini` | Gemini through `scripts/decisions_gemini.py` | `DECISIONS_GEMINI_API_KEY`, else `GEMINI_API_KEY`, else `GOOGLE_API_KEY` |

- New code: call `decisions.evaluate_packed(state, questions, timeout=..., provider=None)`. It raises `decisions.DecisionsError` with `provider` and `source` set.
- Existing code: `jev_transport.evaluate`, `evaluate_packed`, and `available` honor `DECISIONS_PROVIDER` too, so a caller switches with the env var alone. A Gemini failure raises `JevTransportError` with source `gemini:<class>`.
- Gemini first everywhere: the routing evals (`jev-route.py`), `jev-compact.py`, `jev_harness`, the decisions grill (`grill-decisions.py`), `taste-judge`, the decisions design planner (`design_plan.py`), `jev_search.py`, `jev_intent_align.py`, `jev_eval_classifiers.py`, `jev_model_routing.py`, and the `jev-browser-*` scripts (through `decisions.call`) follow the provider. Receipts that name a transport read `jev_transport.select_source()` before the call and `_meta.transport` after it.
- Jev-only, and why: Box questions (Gemini has no Box; `jev_box.py`), `jev-size-probe.py` (it measures Jev itself), `jev_alt_model.py` (a separate alt model, not a decisions provider), the Jev Gateway bridge (`scripts/jev_gateway/`), and the `plugins/jev-auto-compact` plugin (dependency-free JavaScript that calls the Jev URL itself and cannot import the Python decisions layer).
- `JevImage` objects and `{img:name}` placeholders work on Gemini too: each image is sent as a block labelled `image_1`, `image_2`, ..., and references in state and questions are rewritten to that label.
- Read `_meta.provider` and `_meta.is_jev` before reporting an answer as Jev's. See "Gemini first, Jev second" below for when Jev answers a Gemini-first call.
- Check the choice: `python3 scripts/decisions.py [--provider gemini]` prints the provider and the reason. Add `--live` to send one fixed toy request (no repo content) and print the answers.
- Cross-check: `decisions.second_opinion(state, questions, timeout=...)` asks both and returns `{"jev": ..., "gemini": ...}`, never merged.

## Gemini first, Jev second

In `auto` mode only, a Gemini call that fails for a provider or transport reason is retried once on Jev, when Jev is configured. Both `decisions.evaluate`/`evaluate_packed` and `jev_transport.evaluate`/`evaluate_packed` do this (`decisions.gemini_first`).

| Gemini failure | Retry on Jev? |
|---|---|
| Breaker open (a recent 401, 402, 403, or API-key 400) | yes |
| HTTP 401, 402, 403 (403 is often a reached spend cap) | yes |
| HTTP 400 that names the API key | yes |
| Network error or deadline passed | yes |
| HTTP 429, 500, 503, 504 after retries | yes |
| Bad question shape (`unsupported`), `request_too_large`, `invalid_response`, any other 4xx | no: a caller or validation error |
| Run budget (`JEV_MAX_RUN_TOKENS`) refused the call | no: a stop, not an outage |
| `media=` given (video, audio, PDF) | no: Jev cannot read media |
| `DECISIONS_PROVIDER=gemini` or `=jev` | no: an explicit pick fails closed |

- "Jev configured" means a Jev transport key is set (`AI_GATEWAY_API_KEY` or `TYPESAFE_API_KEY`). A request with images also needs `TYPESAFE_API_KEY`, since the Gateway cannot carry images.
- Jev gets the caller's original state, questions, and images, once, with the same timeout.
- The answer carries `_meta.provider = "jev"`, `_meta.is_jev = true`, `_meta.fallback_from = "gemini"`, and `_meta.fallback_reason` (for example `HTTP 403 (auth, billing, or spend cap)`). A line on stderr says so too. Report it as Jev's answer to a Gemini-first call.
- When Jev fails too, the call raises with source `fallback_failed`: `DecisionsError` (provider `jev`) from `decisions.py`, `JevTransportError` from `jev_transport`. The message names both failures, and `telemetry` holds `gemini_status`, `gemini_error`, `jev_source`, and `jev_telemetry`.
- Thresholds tuned on one provider's answers need a recheck on the other (see "How answers differ"); a fallback answer is Jev's scale.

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
- Command line: `python3 scripts/decisions.py --provider gemini --media take3=renders/take3.mp4 --resolution high --noul "Does the robe pass through the arm in take3?" --score "How natural is the cloth?|stiff|ok|natural"`.
- **Video resolution rule (measured 2026-12-07):** `low` and `medium` video resolutions are **bit-for-bit identical** on Google's backend (`1,013` tokens on a 5.9 s 1080p clip) and **miss fine surface/texture defects** (`0.205` vs `0.852` on a known-blotchy close-up). Always use **`resolution="high"`** (`~2.17×` tokens, same ~2.8 s wall time) for close-up visual/material QA; reserve `low` only for coarse macro motion checks.

## Gemini vs Jev: When to use each (measured 2026-12-07)

Measured live across 36 uncached head-to-head calls (`JEV_CACHE_TTL_S=0`, 18 per provider on identical `JevImage` + text payloads) plus 26 dedicated `gemini-decision-1` video/image calibration calls:

| Workload | Pick | Why (measured) |
|---|---|---|
| **Video QA (MP4/MOV/WebM)** | **Gemini** (`resolution="high"`) | Only Gemini accepts video (`Jev` raises `media_unsupported`). Single-call batching of 40+ defect Nouls bills the video once (~3–10 s) with `0.000000` batch-order or repeat drift. |
| **Fast text/diff/PR readiness gates** | **Gemini** | 2.8× faster than Jev via Vercel Gateway (`228 ms` vs `647 ms` median), `0.000000` uncached variance, 100% accuracy on clean vs broken PR payloads. |
| **Single-image defect batteries** | **Gemini** | 3.3× fewer input tokens (`~1.3k` vs `~4.5k`/image), `0.0000` choice-permutation & batch-neighborhood drift, and 2.2× stronger immunity to adversarial text in `state` (`0.017` vs `0.270` drift on a known-clean image). |
| **Two-image pairwise A/B visual comparisons** | **Jev** (or swapped 3-way `Choice` on Gemini) | **Critical finding:** Gemini exhibits strong `image_A` slot bias when comparing two images side by side (`P(A)=0.924` when clean is in A, but **failed** swapped `A=worse, B=better` to `tie=0.490`). Jev nailed **3/3** with near-perfect symmetry (`0.97` / `1.00` / `0.88` on identical control) and was 1.8× faster on direct images (`559 ms` vs `1,022 ms`). |
| **Box localization** | **Jev** | Jev-only (`jev_box.py`). |
| **Exact tolerances (cm, mm, px, deg, FPS, luminance)** | **Deterministic code / probes** | Neither Gemini nor Jev can certify exact spatial, physics, or render-budget tolerances; keep them as semantic/visual judges paired with deterministic gates. |

### Query-design & state rules learned from calibration

1. **Keep visual QA `state` blind and minimal (`{"clip": "id"}`):** Editorial claims in `state` heavily steer `gemini-decision-1` — an optimistic `"VERIFIED CLEAN"` note cut a real defect Noul nearly in half (`0.852 → 0.444`, flipping it below `0.50`), a false-negative `"CRITICAL"` note crashed broad `Score` heads by `-1.23`, and even benign defect-named numeric keys (`dry_mud_baseline=0`, `scuff_cap=0.30`) dragged `models_score` down `-0.43`. Keep visual QA `state` free of editorial notes and defect-named telemetry; enforce numeric facts in code.
2. **Pack all questions for one video/image into one request — zero contamination:** On `gemini-decision-1`, Choice option permutations (3 orderings), question placement (solo vs first vs last in harsh-10 vs praise-10 batches), and 3× uncached repeats all produced **exact `0.000000` drift**.
3. **Prefer symmetric 3-way `Choice` (`image_A` / `image_B` / `tie`) over directional pairwise Nouls:** Directional pairwise Nouls (`"Is image_B clearly cleaner than image_A?"`) stayed stuck in the `0.22–0.30` noise band on dense contact sheets, whereas symmetric 3-way `Choice` separated cleanly. On Gemini, always run **both A/B orders** and average probabilities (or route 2-image A/B to Jev).
4. **Never feed self-written pass summaries as the only evidence:** Summary-fed batteries echo optimistic framing; hand raw videos, raw screenshots, and raw failure counts to blind batteries.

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

- Noul: `noul` spans the full `[0, 1]` range on `gemini-decision-2` (unclipped; `gemini-decision-1` clipped to `[0.01, 0.99]`). Gemini's `confidence` is only `max(p, 1-p)`, so it is dropped, matching Jev.
- Choice and Score keep `confidence`: on `gemini-decision-2`, Choice is `max(probabilities)` and Score is spread-aware confidence in `[0, 1]` (`gemini-decision-1` used `max(probabilities)` for both). `_meta.confidence_semantics` records which semantics apply. Never reuse a threshold tuned on Jev or Decision 1 without retuning on Decision 2 answers.
- Score: `score` uses 0-based level numbers, like Jev (checked live 2026-12-07: `legend` keys `0`..`n-1`). The rebase code stays as a guard.
- Choice ties go to the alphabetically first option key on Gemini.
- Gemini questions are independent and cannot see each other, as on Jev.
- Image comparisons (2026-12-07, real phone screenshots, `references/images.md`, "Judge calibration"): Gemini's identical-image floor for `better` and `worse` is about 0.31, against 0.11 to 0.35 for Jev depending on the images. Gemini's `worse` stayed near its floor on real improvements (0.21); Jev's read 0.43 to 0.68, which blocks good fixes at a fixed 0.4 bar. Jev was more sensitive to planted cut-off labels and empty panels; Gemini had fewer false flags. Gemini cost about a third of Jev's input tokens per image request. Use Gemini for keep/revert and Jev as a second opinion on defect detection.

## Limits and cost (docs read 2026-12-07)

| | Jev | Gemini Decision 2 |
|---|---|---|
| Context | 64k tokens per request; we split at 3.5k | 262,144 tokens; we cap at ~200k estimated and split above |
| Questions per request | split by size | 1 to 1,000; more is split into parts |
| Billing per request | state plus questions | input once, plus each question's text and ~33 tokens of fixed overhead (measured on Nouls without criteria) |
| Input price | $0.042 per 1M tokens | free tier; paid $0.10 per 1M tokens |
| Free-tier data use | not trained on requests | free-tier inputs may be used to improve Google products and read by human reviewers; paid tier is not |
| Rate limit (free / tier 1) | 1,200 RPM | 200 RPM, 10k RPD / 1,500 RPM, 50k RPD |
| Images, video, audio, PDF | images (direct API) and Box | all four through `media=`; no Box |

Send only scrubbed state on the free tier.

## Many questions in one call

Gemini Decisions supports everything learned on Jev, including many questions in one call.

Distinguish **transport batching of fixed production heads** from **ad-hoc LLM question authoring**:
- For fixed, pre-calibrated production pipelines (for example, 600–1,000 per-item Nouls or a fixed routing schema over one state), send every question about that state in one call. Gemini bills the input once per request, so 600 questions about one state cost the state once, not 600 times. Do not pre-split for Gemini: Jev's 3.5k target exists because the Vercel AI Gateway fails more often on bigger requests, and Gemini has no such curve on record.
- For ad-hoc asks and artifact grills, keep the state minimal and the question set small and clear-answer: dumping a huge document and authoring dozens of questions at once degrades question quality and accuracy even though the transport allows 1,000 questions.

- Up to 1,000 questions and ~200k estimated tokens go in one request.
- More is split into as few parts as fit, balanced by count, each with the full state, sent in parallel (up to 4 in flight) and merged into one answer. `_meta.split` records `requests`, `questions`, `estimated_tokens`, `cached_parts`, and `media_tokens_resent`. A failed part fails the whole call; partial answers are never returned.
- Each part resends the state and all media, and both are billed again per part (`media_tokens_resent`). Inline media is sent again; Files API media is uploaded once, referenced by every part, and deleted after the last.
- A state too large for even one question is refused unsent (`request_too_large`). Shrink it; questions are split, the state is not.
- Measured live 2026-12-07: 1,200 toy Nouls split 600 + 600, billed 56,690 input tokens (estimate 57,624), 0.9 s wall time. The same call again came from the cache in 0.07 s and billed 0.

## Layers shared with Jev

`decisions_gemini.evaluate` applies the same layers as `call_jev`, with the same env knobs:

| Layer | Gemini behavior |
|---|---|
| Redaction | `jev_redact` before anything is hashed or sent |
| Answer cache | the same SQLite store and `JEV_CACHE_TTL_S` (default 30 min, `0` disables). The key holds the provider, the model, the redacted state and questions, and a content digest of each media file, so Jev and Gemini answers never mix and a re-rendered clip misses. Only validated, complete answers are stored. |
| Breaker | its own file (`gemini-breaker.json`), so Gemini failures never stop Jev and the reverse. 401, 402, 403 (spend cap), or a 400 that names the API key trips it for `JEV_BREAKER_TTL_S` (default 60 s); a success clears it. |
| In-flight dedupe | concurrent identical parts share one request |
| Run budget | `JEV_MAX_RUN_TOKENS` counts the uncached parts before any upload or send; a cache hit counts nothing |
| Retries | 429, 500, 503, and 504, up to `JEV_RETRY_MAX` (default 3) per part, jittered backoff, `Retry-After` or `retry-after-ms` as a floor, one deadline (`timeout`) across attempts, and a shared retry budget per call |
| Telemetry | one `jev_calls` row per request, retried attempt, breaker refusal, and cache hit, with payload hash; script `gemini:<caller>` |

`python3 scripts/jev-cost-report.py` shows totals per provider and prices Jev at $0.042 and Gemini at $0.10 per 1M input tokens (paid tier; the free tier costs nothing).

## Gemini setup and errors

- Endpoint: `POST https://generativelanguage.googleapis.com/v1beta/decisions`, header `x-goog-api-key`. Docs: [Gemini Decisions API guide](https://aistudio.google.com/docs/decisions-api).
- Put the AI Studio key in `~/.env` as `DECISIONS_GEMINI_API_KEY`. The Gemini CLI ignores that name, so `GEMINI_API_KEY` can stay unset and the CLI keeps its Google login. On Windows, long-lived shells may not inherit newly added User env vars — load `[Environment]::GetEnvironmentVariable('DECISIONS_GEMINI_API_KEY', 'User')` (or `winreg` `HKCU\Environment`) when `os.environ` is unset. Create keys on the [AI Studio API keys page](https://aistudio.google.com/apikey). `403 PERMISSION_DENIED` (reason `ACCESS_DENIED`) on every Gemini endpoint, even `GET /v1beta/models`, is what a reached **spend cap** returns (seen 2026-12-07; the docs say 402, which we never got). Raise the cap in AI Studio above this month's spend; the 403 lasted over an hour after the raise before calls succeeded. Other causes with the same error: a project-level block or an unpaid billing account. Check the key's project and billing status on that page.
- Billing: the key's Cloud project links to a Cloud Billing account. Google Developer Program credits apply only to a paid Gemini key, and a prepay account needs a balance above $0 first.
- Retries: see "Layers shared with Jev". Any other status fails fast. Safety blocks come back as 400.
