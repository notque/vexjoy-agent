# Review, feedback and delivery

A cloud session cannot watch or listen. The review is done with contact sheets, stills, tables and
a human watching a preview. Six cuts of ROAD TO THE BIG TIME went out this way; each review below
changed the next cut.

## Review a cut before sending it

| Step | Command | Look for |
|---|---|---|
| Whole-cut contact sheet | `python scripts/promo/compose/compose.py --sheet tmp/promo/sheet.jpg --every 0.75` | every shot readable as a thumbnail; captions over quiet frame areas; no caption over a game banner; VS cards landing; the thumbnail (frame 0) clean |
| Stills at suspect times | `compose.py --frames 8.3,20.1,49.3 --out tmp/promo/stills` | the exact frame under a banner, a count, a landing; cursor or tooltip in frame; a dropped layer |
| Pace lint | `python "$SKILL/scripts/edl_table.py" tmp/promo/edl.json --strict` | shots under 0.45 s, footage over 1.15×, zoom over 2.5, captions or VS cards under 0.9 s (cut 6 passes clean) |
| Loudness per beat | `python "$SKILL/scripts/beat_levels.py" tmp/promo/audio/mix.wav --timeline scripts/promo/timeline.json` | holes; a section 6 dB under its neighbours; the tail fading where the picture ends |
| Crowd cue audit | `PROMO_DEBUG=1 python scripts/promo/audio/mix.py \| grep crowd` | a boo on the player's play; a pop on a heel hit; two reactions of the same kind back to back (the second is dropped) |
| Balance table | printed by `mix.py` | `audio.md`, "The mix" |
| Take sheets | `python "$SKILL/scripts/take_sheet.py" tmp/promo/takes/<take> --out tmp/promo/<take>.jpg` | after `deglitch.py`: no half-rendered frames |

Fix, rebuild only what changed (a cue or level change: `mix.py` and a remux; a caption: `edl.mjs`,
`overlays.mjs`, render; a take: capture, then everything), then render.

## Send the preview

- 720p at 2.4 to 3 Mbit (17 to 19 MB for 61 s) so it opens in the app and on a phone; the final 1080p60
  stays on disk, named with the cut number.
- Send it with: what changed since the last cut (three to six lines), the length, and every trade-off
  (frame stepping where 60 fps footage was slowed, a caption removed because a banner sat there, a
  move swapped). The reviewer decides faster with the trade-offs stated than by finding them.
- One cut per message. A fix found after sending waits for the next cut unless it is a bug in the file
  itself.

## Review feedback to fix (ROAD TO THE BIG TIME, cuts 1 to 6)

| Feedback | Cause | Fix |
|---|---|---|
| Too fast to see or understand (cut 1, 15 s at 128 BPM) | 16th-note cuts, 1.4 to 1.7× footage, 0.6 s captions | 96 BPM, holds of 1 s and up, captions 1.2 s and up, slower creator flips and roulette (cut 2) |
| Does not say it is a card game | the reel showed impacts, not play | hook caption "A wrestling card game"; captions on the table set and end card; then a full-screen turn (cut 3) |
| Captures not in the poster style | takes were from an older build | recapture every take on the current build; new boot path (cut 2) |
| Cut 2 still has wrong, old sounds | stand-in CC0 sounds and crowd | log the game's sounds during capture, rebuild them offline; the crowd from the shared engine (cut 3) |
| Needs more gameplay: the whole screen while cards are played | no shot showed the UI whole | the `turn` take: four cards, end turn, the enemy's hit, a new hand, full screen, 7.5 s, captioned (cut 3) |
| Ends on a sizzle reel; longer is fine | the roster montage closed the cut | `layout` reorder: roster before the main event; finisher, 1-2-3, WINNER, title close it (cut 3) |
| The creator should show options being picked | random rolls on 16ths | the `studio` take: ten picks one at a time, full screen, 6.25 s (cut 4) |
| Tattoo changes are hard to see; pick obvious changes | ink and hair are small at 720p | picks that change the figure: build, hat, mask, face paint, three outfits, two colour schemes (cut 4) |
| Some parts still too fast; a full minute is fine (cut 4, 46 s) | the table-to-roulette half still ran at cut-1 pace | `layout` stretch `k` 1.5 to 4 on those blocks; 61 s (cut 5) |
| The One Winged Angel does not read as itself; pick a finisher that does | the move's pictogram reads as a lift, not the move | Busaiku Knee: a dedicated pictogram with a run-in and a knee to the face; run-in at 0.42×; `IMPACT` 260 (cut 5) |
| Crowd boos the player's cards; it should cheer them and boo the enemy's attacks | an edit boo at the turn's start held the reaction slot for 7 s; the engine drops a second reaction | the boo removed, a pop on the first card landing, the game's own boo on the enemy's hit; a reaction of the other kind now cuts in with a 0.25 s fade (cut 6) |
| (found in self-review) a 1 s music hole mid-video | the end fade at cut beat 56 sat past every layout block and stayed unmapped | beats past the last block follow it, in edl, score and mix |
| (found in review) "Hits pop the crowd" caption under the game's "THE CROWD IS BUILDING!" banner | the game's own callout on that beat | only the band kept, moved under the banner |

Patterns in that table: pace problems are solved by stretching blocks, never by cutting shots; "what is
this game" problems are solved by showing the whole screen and captioning the rule; sound problems are
solved by logging what the game plays, not by better stand-ins; a move that does not read is swapped, not
re-shot.

## Machine checks before sending

Run these on every file you send or upload. A contact sheet shows what a shot looks like. These checks find faults a sheet hides: a dropped frame, a one-frame black flash, a retimed section, a remux that re-encoded the picture.

| Check | Command | Fails on |
|---|---|---|
| Frames | `python "$SKILL/scripts/delivery_check.py" frames out.mp4 --cuts 0,8.25,20.5` | a timestamp that isn't frame ÷ fps; a black or blank run under 3 frames that isn't at the start or end; a frame repeated inside motion (stutter); a cut time that doesn't land on a keyframe |
| Picture unchanged | `python "$SKILL/scripts/delivery_check.py" packets last.mp4 new.mp4` | any encoded video packet that differs. Run it after a sound-only change: the picture must be byte-identical |
| Stems | `python "$SKILL/scripts/delivery_check.py" stems mix.wav stem-a.wav stem-b.wav` | stems that don't add up to the mix, or different lengths |

Title cards and holds are listed under `holds` and don't fail. Add `--strict-dup` for a cut that should have no still frames. Pass `--cuts` only for cuts that must start on a keyframe: stream-copy joins and chapter marks. The script finds ffmpeg on PATH, in `FFMPEG`, or in the `imageio-ffmpeg` package. A pass means no faults were found. It doesn't mean the cut looks right.

## Delivery

| Output | Encode |
|---|---|
| YouTube (upload the full file) | `compose.py --audio mix.wav --crf 16 --maxrate 20M` (bufsize 2× maxrate, `+faststart`, yuv420p, high profile); 1080p60; about 1.6 MB/s |
| X / Twitter | same file if under 512 MB and 2:20; otherwise `-crf 18 -maxrate 10M -bufsize 20M -g 120 -ar 48000 -b:a 192k` |
| Preview for the reviewer | `-vf scale=1280:720 -b:v 2.4M -maxrate 3M -bufsize 6M -c:a aac -b:a 160k` |
| Sound-only change | `ffmpeg -i last.mp4 -i mix.wav -map 0:v -map 1:a -c:v copy -c:a aac -b:a 320k -shortest` |

YouTube title and description template (the cut-6 copy):

```
Road to the Big Time | Wrestling Deckbuilder Trailer

Every move is a card. Build your wrestler, work the crowd, and fight your way from the indies to the big time.
Play now: https://5starbooker.com/game

- Create your wrestler: build, masks, face paint, outfits, colours
- Every move is a card: drag it into the ring, and hits pop the crowd
- Work the crowd: fill the meter for your signatures and finishers
- Steal finishers from the wrestlers you beat
- Go hardcore: tables, thumbtacks, light tubes, barbed wire, kendo sticks
- Blood and the Muta Scale
- Target body parts and make them tap
- 85 opponents between you and the main event

Chapters
0:00 Create your wrestler
0:08 Every move is a card
0:16 Tables, blood & hardcore
0:36 Body parts, the roster & the main event

#wrestling #prowrestling #deckbuilder #cardgame #indiegame #roguelike
```

Check numbers that come from captions (the roster count) against the game data before publishing,
and add the price or "free to play" when known.

## Git hygiene

- `tmp/promo/` is gitignored. Rendered videos at the repo root go in `.git/info/exclude` (one line
  per file), never in the repo.
- Commit the pipeline after every cut with the cut's reasoning in the body: the commit log is the
  edit history (`git log -- scripts/promo`).
- The game repo's pre-push hook runs the whole unit suite; push in the background with a long timeout
  and read the log, or the push looks hung.
- Run the game's formatter on the promo scripts before committing (lint-staged formats staged files
  on commit; ESLint ignores `scripts/**/*.tsx`).
