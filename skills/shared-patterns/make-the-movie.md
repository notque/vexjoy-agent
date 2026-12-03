# Make the movie, not the documentary

Canonical product and game-design philosophy for games, simulations, 3D scenes, and interactive UI.

## Origin and core rule

Inspired by the 2K Games insight on unforgettable simulation games: a documentary is accurate, dry, and niche; a great movie stays rooted in truth and authenticity while feeling emotionally alive, dramatic, packed with human micro-details, and fun.

Push simulation realism as high as possible. Keep realism alive so it heightens fun instead of turning sterile. Invest obsessively in the subtle human micro-details most builders skip.

Micro-details deepen the core moment; they never add busyness around it. First boil the screen to its quintessence (see [UI design judgment](./ui-design-judgment.md), section 1), then make that essence feel alive.

## When to use

Load this pattern before designing, building, or reviewing any:

- Game or sports simulation
- 3D scene or spatial experience
- Interactive web app or visual showcase
- UI/UX flow, reveal, feedback loop, or visual polish pass

## Documentary vs. movie vs. cheap arcade

| Dimension | Documentary | Movie (target) | Cheap arcade |
|---|---|---|---|
| Underlying truth | Accurate rules and data, presented flatly | Deep simulation and domain truth preserved intact | Fake shortcuts, rubber-banding, cartoon physics |
| Human micro-details | Absent; entities snap between states | Rich behaviors 2 seconds before, during, and after every beat | Loud gimmicks that ignore real human behavior |
| Presentation and pacing | Sterile camera, flat lighting, raw stat dumps | Broadcast or cinema framing, real materials, reactive audio, earned beats | Neon glow, constant noise, chaotic effects on routine actions |
| Player or user feeling | Informed, bored, detached | Immersed, energized, invested in every moment | Distracted, skeptical of sim credibility |
| Ship verdict | Unfinished; reject as baseline-only | Ready to ship | Reject; undermines core credibility |

## Four operating standards

### 1. Authenticity is the floor, drama and joy are the goal

Preserve simulation truth without fake arcade shortcuts. Technically accurate, lifeless output ("RB gained 7 yards", "menu works", "audio plays") is documentary-grade and unfinished. Treat mechanical correctness as the entry ticket, then build the drama, tension, and joy on top of real systems.

### 2. Obsess over human micro-details

For every interaction or simulation beat, ask: *"What do real humans actually do in the 2 seconds before, during, and after this moment?"*

- **Sports and games:** pre-snap cadence claps, pointing out the MIKE, guards tapping the center's hip, WRs checking with the line judge, DLs throwing hands up on quick throws, churning drag tackles and gang tackles, bone-rattling big hits with turf spray, first-down arm chops, DB incomplete arm-waves, teammates jogging over to help someone up, 4th-quarter hands-on-knees fatigue, refs signaling calls, coaches reacting on the sideline, kickers doing their step-back routine, crowd swells and camera flashes on clutch downs.
- **Apps, web, and tools:** tactile micro-feedback, expressive transitions, earned celebration moments, personality-rich copy, atmospheric craft, and sensory polish that respects the user's time.

### 3. Presentation multiplies depth

Frame real depth with broadcast and cinema-grade craft: strong lighting contrast, telephoto and hero camera choreography, reactive soundscapes, real materials and textures, and pacing that gives big moments room to breathe without slowing routine flow.

### 4. Failure modes to reject and replace during planning and review

| Failure trap | Symptom | Do instead |
|---|---|---|
| "Accurate = Finished" | Dry data dumps, T-posed mannequins, sterile gray voids, flat stat tables where a dramatic reveal belongs | Build authentic framing, living secondary animation, and dramatic reveals for key moments |
| "Arcade Over Realism" | Neon glow, cartoon physics, fake outcomes that undermine sim credibility | Derive drama from hyper-real craft, real materials, and faithful physics |
| "Busy Is Not Alive" | Extra HUD panels, stat readouts, badges, and effects on every element; motion and chrome that serve no moment | Boil each screen to its [quintessence](./ui-design-judgment.md), then put the craft into the core moment |
| "Skip the Small Stuff" | Cutting micro-behaviors, secondary reactions, environmental life, or post-action human moments as optional polish | Scope before, during, and after human micro-details as core items in the plan, never deferrable nice-to-haves |

## Micro-detail checklist

### Planning

- [ ] Name the core simulation or domain truths that must stay intact.
- [ ] Map the 2 seconds before, during, and after each hero moment.
- [ ] Scope 3-5 human micro-details and secondary reactions as core build items, not optional polish.
- [ ] Separate routine interactions (fast, quiet, responsive) from high-stakes beats (dramatic framing, room to breathe).

### Implementation

- [ ] Add anticipation cues before the action fires (stance, cadence, hover, priming feedback).
- [ ] Layer physical and secondary reactions during impact (turf spray, momentum carry, recoil, tactile response).
- [ ] Build post-action human moments (teammates helping each other up, fatigue posture, official calls, earned completion states).
- [ ] Populate environmental life (sideline reactions, crowd swells, camera flashes, ambient motion, real surface materials).
- [ ] Match lighting contrast, camera framing, and reactive audio to the emotional weight of the beat.
- [ ] Keep routine actions fast and crisp so dramatic pacing never drags everyday flow.

### Visual and UX review

- [ ] Watch the experience with debug overlays hidden and audio muted, then with audio on.
- [ ] Verify every flourish reinforces domain truth instead of drifting into cheap arcade tricks.
- [ ] Check that secondary actors and surroundings react to the main event instead of freezing in idle loops.
- [ ] Confirm key reveals feel staged and memorable while repeated controls stay instant.

## Pre-completion review questions

Answer all five before declaring any game, simulation, or interactive UI task complete:

1. What 3-5 subtle human micro-details would make someone mistake this for a real broadcast or blockbuster experience?
2. What happens in the 2 seconds before, during, and after the main moment?
3. If you stripped the debug labels and watched silently for 10 seconds, does it feel like a living movie or a dry documentary?
4. Does any visual or audio flourish undermine the underlying simulation or domain truth (cheap arcade drift)?
5. Do big moments breathe while routine actions stay fast and responsive?

## Related patterns

- [UI design judgment](./ui-design-judgment.md) - structural hierarchy, layout, typography, and visual checks for screens and overlays.
- [Dense-Complete Writing standard](./dense-complete-writing.md) - concise wording rules for UI copy and documentation.
- [Anti-Rationalization](./anti-rationalization-core.md) - completion gates that block shipping unfinished work.
