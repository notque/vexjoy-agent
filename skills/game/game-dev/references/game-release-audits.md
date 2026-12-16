# Game release audits

Six release checks that are not about frame rate: netcode, accessibility, save
data, determinism and replay, crash and error telemetry, and localization.
Speed lives in `game-perf-audit.md`; screen UI lives in
`skills/shared-patterns/console-game-ui.md`.

Run the matching audit before a release and after any change to its system.
Mark an audit `n/a (game)` when the game has no such system, such as a
single-player game with no netcode.

## Rules

- **Test the real path.** Run each check in a built game, not by reading code.
- **Break it on purpose.** Each audit has a fault to inject: drop packets, kill
  the process mid-save, switch the language. A check that never failed proves
  nothing.
- **No personal data in evidence.** Strip names, emails, IPs, and tokens from
  logs, saves, and crash reports before you keep them as evidence.
- **Defaults are defaults.** A game may set stricter targets in its
  `AGENTS.md`.

## Netcode

For any game with online play, co-op, or server-authoritative state.

| Check | Measure | Usual fixes | Pass |
|---|---|---|---|
| Tick rate and bandwidth | Server tick rate; bytes per player per second in a full match | Send deltas, not full state; quantize positions and angles; send only what is relevant to each player | Bandwidth per player within the game's budget at full player count |
| Latency and loss | Play at 150 ms latency with 2% packet loss and 30 ms jitter (Chrome DevTools throttling, `tc netem`, Unity Network Simulator, Unreal `NetEmulation`) | Client prediction with server reconciliation; entity interpolation; lag compensation for hits | The game stays playable and fair; no rubber-banding on the local player |
| Authority and cheating | Send a forged message for each client action: teleport, extra damage, a free purchase | Server validates every action; clients send intent, not results; rate-limit actions | Every forged message is rejected and logged |
| Disconnect and rejoin | Drop a client mid-match, then rejoin | Rejoin restores state from the server; AI or a pause covers the gap | Rejoin within 10 s restores the match |

## Accessibility

| Check | Measure | Usual fixes | Pass |
|---|---|---|---|
| Control remapping | Remap every action on keyboard and gamepad | A rebinding screen; no action bound to only one hard-coded key | Every action is remappable and persists |
| Subtitles and captions | Play every voiced line and key sound | Subtitles with speaker names; captions for key sounds; adjustable size and background | Every voiced line has a subtitle; size can scale up to 200% |
| Color vision | View the game through deuteranopia, protanopia, and tritanopia filters (DevTools Rendering panel, Unity or Unreal post filters) | Pair color with shape, icon, or pattern; a colorblind option | No state is shown by color alone |
| Motion and flashing | Measure screen shake, camera bob, and flashes | Settings to reduce shake and motion; honor `prefers-reduced-motion` on web; no flashing above 3 times per second | Reduced-motion setting removes shake and bob; no flash above 3 Hz |
| Text size and contrast | Read the HUD and menus at couch distance on a 720p screen | Scalable UI text; contrast 4.5:1 for body text | All text readable at the smallest supported resolution |
| Difficulty and timing | Try every timed input | Assist options: slower game speed, longer input windows, skip for hard sections | Timed challenges have an assist option |

## Save data

| Check | Measure | Usual fixes | Pass |
|---|---|---|---|
| Crash-safe writes | Kill the process during a save, 20 times | Write to a temp file, flush, then rename over the old save; keep the last good backup | The game always loads the last good save |
| Version migration | Load saves from every shipped version | A version field in every save; a migration step per version; tests with old save fixtures | Every old save loads and plays |
| Corruption recovery | Truncate and garble a save file | Checksums; fall back to the backup; tell the player in plain words | A corrupt save never crashes the game or erases progress silently |
| Size and location | Save size after a long session; storage location per platform | Store only state, not derived data; platform save paths and cloud-save limits | Save size within platform limits; saves never land in a web-served or shared directory |

## Determinism and replay

For games with replays, lockstep netcode, catch-up simulation, or seeded
procedural content.

| Check | Measure | Usual fixes | Pass |
|---|---|---|---|
| Same input, same result | Run the same seed and input log twice, and on two machines; hash the state every N ticks | Fixed timestep; seeded RNG owned by the simulation; no wall-clock time, `Math.random`, or unordered map iteration in simulation code | State hashes match for the whole run |
| Replay sync | Record a match, then replay it | Record inputs and seed, not frames; version replays with the simulation | Replay matches the original to the last tick |
| Float drift | Compare long runs across browsers or platforms | Fixed-point or integer math for authoritative state; avoid transcendental functions in lockstep code | No divergence across target platforms |

## Crash and error telemetry

| Check | Measure | Usual fixes | Pass |
|---|---|---|---|
| Errors reach us | Throw a test error, an unhandled promise rejection, and a native crash | `window.onerror` and `unhandledrejection` handlers; Unity `Application.logMessageReceived` and Cloud Diagnostics; Unreal Crash Reporter; one reporting endpoint | Each test error appears in the dashboard with build, scene, and device |
| Useful context | Read one report | Build ID, scene, last player actions (breadcrumbs), device and GPU, frame rate | A developer can reproduce from the report alone |
| Privacy | Read the payload | Strip names, emails, IPs, tokens, and free-text input; hash player IDs | No personal data or secrets in any report |
| Noise | Error rate per session over a play session | Group duplicates; rate-limit repeats; fix the top error before adding more logs | Top errors are grouped and counted, not spammed |

## Localization

| Check | Measure | Usual fixes | Pass |
|---|---|---|---|
| Text overflow | Switch to a long language (German) and a pseudo-locale that pads every string by 40% | Flexible layouts; auto-shrink with a minimum size; wrap instead of clip | No clipped or overlapping text on any screen |
| Font coverage | Switch to a CJK language and one with accents | Fonts with full glyph coverage, or fallback fonts | No missing-glyph boxes |
| No hard-coded text | Search source for string literals in UI; check for text baked into images | String tables with keys; text drawn at runtime over images | Every player-facing string comes from a string table |
| Formats | Check numbers, dates, and currency in each locale | `Intl.NumberFormat` and `Intl.DateTimeFormat` on web; engine locale APIs | Numbers and dates follow the locale |

## Report

```markdown
Build: <build/commit>, <platform>, <date>

| Audit | Fault injected | Result | Pass | Top fix |
|---|---|---|---|---|
| Netcode | 150 ms, 2% loss, forged messages | ... | yes/no/n/a (game) | ... |
| Accessibility | remap, colorblind filters, reduced motion | ... | yes/no | ... |
| Save data | kill mid-save x20, old saves, corrupt file | ... | yes/no/n/a (game) | ... |
| Determinism | same seed twice, two machines | ... | yes/no/n/a (game) | ... |
| Crash telemetry | test error, rejection, native crash | ... | yes/no | ... |
| Localization | pseudo-locale, CJK, long language | ... | yes/no/n/a (game) | ... |
```
