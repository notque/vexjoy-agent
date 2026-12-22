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

| Check | Measure | Pass |
|---|---|---|
| Tick rate and bandwidth | Server tick rate; bytes per player per second in a full match | Bandwidth per player within the game's budget at full player count |
| Latency and loss | Play at 150 ms latency with 2% packet loss and 30 ms jitter (Chrome DevTools throttling, `tc netem`, Unity Network Simulator, Unreal `NetEmulation`) | The game stays playable and fair; no rubber-banding on the local player |
| Authority and cheating | Send a forged message for each client action: teleport, extra damage, a free purchase | Every forged message is rejected and logged |
| Disconnect and rejoin | Drop a client mid-match, then rejoin | Rejoin within 10 s restores the match |

## Accessibility

| Check | Measure | Pass |
|---|---|---|
| Control remapping | Remap every action on keyboard and gamepad | Every action is remappable and persists |
| Subtitles and captions | Play every voiced line and key sound | Every voiced line has a subtitle; size can scale up to 200% |
| Color vision | View the game through deuteranopia, protanopia, and tritanopia filters (DevTools Rendering panel, Unity or Unreal post filters) | No state is shown by color alone |
| Motion and flashing | Measure screen shake, camera bob, and flashes | Reduced-motion setting removes shake and bob; no flash above 3 Hz |
| Text size and contrast | Read the HUD and menus at couch distance on a 720p screen | All text readable at the smallest supported resolution |
| Difficulty and timing | Try every timed input | Timed challenges have an assist option |

## Save data

| Check | Measure | Pass |
|---|---|---|
| Crash-safe writes | Kill the process during a save, 20 times | The game always loads the last good save |
| Version migration | Load saves from every shipped version | Every old save loads and plays |
| Corruption recovery | Truncate and garble a save file | A corrupt save never crashes the game or erases progress silently |
| Size and location | Save size after a long session; storage location per platform | Save size within platform limits; saves never land in a web-served or shared directory |

## Determinism and replay

For games with replays, lockstep netcode, catch-up simulation, or seeded
procedural content.

| Check | Measure | Pass |
|---|---|---|
| Same input, same result | Run the same seed and input log twice, and on two machines; hash the state every N ticks | State hashes match for the whole run |
| Replay sync | Record a match, then replay it | Replay matches the original to the last tick |
| Float drift | Compare long runs across browsers or platforms | No divergence across target platforms |

## Crash and error telemetry

| Check | Measure | Pass |
|---|---|---|
| Errors reach us | Throw a test error, an unhandled promise rejection, and a native crash | Each test error appears in the dashboard with build, scene, and device |
| Useful context | Read one report | A developer can reproduce from the report alone |
| Privacy | Read the payload | No personal data or secrets in any report |
| Noise | Error rate per session over a play session | Top errors are grouped and counted, not spammed |

## Localization

| Check | Measure | Pass |
|---|---|---|
| Text overflow | Switch to a long language (German) and a pseudo-locale that pads every string by 40% | No clipped or overlapping text on any screen |
| Font coverage | Switch to a CJK language and one with accents | No missing-glyph boxes |
| No hard-coded text | Search source for string literals in UI; check for text baked into images | Every player-facing string comes from a string table |
| Formats | Check numbers, dates, and currency in each locale | Numbers and dates follow the locale |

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
