---
name: game-dev
description: "Game development with Sculta (Forma), BoneDry rigging, animation, XPBD cloth, rigid props and GLB edits, asset pipelines, game design, Phaser, Unity CLI and builds, vanilla JS frontend, GM mode, and match booking."
user-invocable: true
allowed-tools:
  - Read
  - Write
  - Edit
  - Bash
  - Grep
  - Glob
  - Task
  - Skill
routing:
  not_for: "non-game frontend (use frontend), non-game backend (use workflow)"
  triggers:
    - game design
    - game hot reload
    - modular hard-surface kit
    - sculta
    - forma
    - bonedry
    - hullyeah
    - jolteon
    - caulker
    - clipen
    - hypbr
    - rootcause terrain
    - sprite stacking
    - convex collision hulls
    - nebula game tools
    - animate a hinged prop
    - XPBD cloth
    - hinge pivot
    - decal anchor
    - game design audit
    - game improvement
    - follow our game rules
    - bring the game up to standard
    - polish the game
    - make it feel like a console game
    - core loop
    - game feel
    - game balance
    - game economy
    - make game
    - parametric game prop
    - solid modeling and CSG
    - profile extrusion and pipe sweeps
    - named rigid parts and assembly previews
    - simplify generated prop mesh
    - game pipeline
    - hot reload game scenes
    - in-game editor
    - multiplayer rooms
    - game runtime inspection
    - game quality scaling
    - mobile game controls
    - game audio
    - deploy game
    - phaser
    - 2d game
    - platformer
    - arcade physics
    - tilemap
    - AI sprite
    - generate sprite
    - spritesheet pipeline
    - animated spritesheet
    - large GM implementation
    - GM systems overhaul
    - pixel art
    - screen shake
    - game qa
    - render audit
    - render performance audit
    - gpu performance audit
    - per-pixel shading
    - overdraw
    - gpu culling
    - occlusion culling
    - gpu resident drawer
    - gpu resident drawing
    - draw calls
    - per-frame allocations
    - gc alloc
    - game performance audit
    - animation culling
    - staggered npc updates
    - sleeping physics
    - catch-up simulation
    - dirty flags
    - spatial grid
    - chunk streaming
    - object pooling
    - frame pacing
    - shader warmup
    - asset size audit
    - soak test
    - release audit
    - accessibility audit
    - netcode audit
    - save data audit
    - localization audit
    - unity cli
    - unity editor
    - unity project
    - unity hub
    - unity license
    - unity batch mode
    - unity batchmode
    - unity.exe
    - editmode tests
    - playmode tests
    - pixijs
    - pixi.js
    - pixi react
    - "@pixi/react"
    - 2D WebGL
    - GPU particles
    - combat renderer
    - normal map 2D
    - pixi filters
    - sprite rendering GPU
    - rive
    - rive-app
    - skeletal animation
    - character animation
    - spine animation
    - animation state machine
    - idle animation
    - hit reaction animation
    - "@rive-app/react-canvas"
    - .riv files
    - combat effects
    - CSS particles
    - particle replacement
    - framer motion combat
    - combat animations
    - card transforms
    - CSS 3D
    - combat juice
    - visual effects upgrade
    - effects.ts
    - combat polish
  pairs_with:
    - frontend
    - workflow
  complexity: Comprehensive
  category: game-development
---

# Game Development

Review one continuous sequence at normal speed with sound. Check setup, action and consequence in live play and under a second condition. Verify readability with explanatory overlays hidden.

Six modes: **Design** (diagnosis, auditing, improvement), **Pipeline** (full
lifecycle orchestration), **Sprite** (AI sprite generation), **Phaser** (2D
engine builds), **Unity** (`unity` CLI, batch builds, tests, licensing), **GM**
(large multi-system implementations). Cross-cutting concerns (audio, QA,
deploy) load as needed. Classify the request and follow the matching section.

## Core philosophy: Make the Movie, Not the Documentary

Before designing, building, or reviewing any game, simulation, or interactive experience, load `skills/shared-patterns/make-the-movie.md`. Treat simulation realism as the floor, scope before/during/after human micro-details as core work, and verify every build against its pre-completion questions.

## Core rule: console game UI, never web UI

Every game screen follows `skills/shared-patterns/console-game-ui.md`: it must pass "would this exact screen appear in a shipped Steam or Xbox game?" Load it before you build, change, or review any loading screen, title, onboarding, menu, HUD, reveal, results, or settings screen. Its 10 hard rules (no page scroll, no footers or web chrome, tactile buttons, UI SFX, live cinematic backgrounds, authored loading, controller-first input, screen transitions, no browser tells, couch-readable) bind every mode. Run `python3 scripts/game-ui-check.py <ui-dir>` and fix every error before you report.

## Core rule: interaction feel

Every screen, control, and key moment applies `skills/shared-patterns/interaction-feel.md` (coyote time, hitstop, impact frame, perceived latency, optimistic UI, graceful degradation, progressive disclosure, information scent). Game feel and UI feel are the same craft: build them in, don't bolt them on.

## Core rule: real data, sourced facts

Simulations, balance tests, and generated content run on the game's real
data. Facts about real people, teams, events, or places come from a cited
source, never from memory or invention. When a source is missing, mark the
item as unverified instead of filling it in.

## Live game development

For playable prototypes, gameplay changes, scene editing, runtime debugging, controls, performance or multiplayer, load [Live game development](references/live-game.md) before implementation. Start with one playable room and patchable entity state. Preserve the live session between small tested changes. Present a step-by-step plan and wait for approval before major core rewrites. Skip runtime setup for standalone asset work.

## Mode Selection

| Mode | Signals |
|------|---------|
| **Design** | game design, improve game, retention, churn, core loop, audit, game feel, balance, economy |
| **Pipeline** | make game, scaffold, game lifecycle, game audio, deploy game, game QA |
| **Sprite** | AI sprite, generate character, portrait, spritesheet, animated sheet, pixel art |
| **Phaser** | Phaser, 2D game, platformer, arcade physics, tilemap, side scroller |
| **Unity** | Unity project, `unity` CLI, `Unity.exe -batchmode`, `-executeMethod`, Unity build or tests, Unity license error, exit code 198 |
| **GM** | large GM implementation, multi-system GM, CPU systems, multi-wave overhaul |

If the request spans modes, load both primary references. Design + Pipeline is
common (design an improvement then implement it). Sprite + Phaser is common
(generate assets then wire into a Phaser game).

---

## Design Mode

Evidence-led game design diagnosis with 61 runnable capabilities. Start from
repository evidence; never guess when the repo can answer.

### Workflow

1. **Intake.** Read target repository's governing files. Search for game, product, UI, analytics, and research guidance. Use file search to find design docs, player copy, rules, UI, config, tests, analytics, issues. Separate facts into: observed, documented, measured, inferred.
2. **Ask only what the repo cannot answer.** Which player moment matters? What external evidence exists (playtests, telemetry, reviews)? Which constraints bind (platform, phase, team, time)?
3. **Load references.** Route greedily -- load every module that could change the recommendation:

| Signal | Load |
|--------|------|
| Promise, fantasy, loops, goals | `references/core-loop-and-pillars.md` |
| Ideation, novelty, removal, reuse | `references/creative-and-options.md` |
| Player motives, personas, values | `references/player-and-social.md` |
| Information, bias, randomness | `references/cognition-and-choice.md` |
| Failure, difficulty, fairness | `references/fairness-and-failure.md` |
| FTUE, flow, friction, session | `references/pacing-and-return.md` |
| Co-op, competition, social | `references/social-and-competitive.md` |
| Rewards, currencies, passes | `references/progression-and-economy.md` |
| Pitch, mood, prototype | `references/emotion-and-presentation.md` |
| Micro-details, presentation bar, documentary vs. movie craft | `../../shared-patterns/make-the-movie.md` |
| Scope, sequence, estimates | `references/planning-and-production.md` |
| Full health report | All modules + `references/full-diagnostic.md` |

4. **Diagnose.** Trace the player path: cue -> interpretation -> choice -> response -> cost/reward -> feedback -> next intention. State player consequence, evidence, competing explanations, confidence, severity.
5. **Decide.** Offer 2-5 distinct options. For each: player-visible change, pillar fit, scope, dependencies, effort, reversibility, success metric, stop rule. Prefer reversible experiments. Reject dark patterns.
6. **Completion gate.** Every finding has evidence or is marked as inference. Every recommendation has a validation plan.

### Discovery Mode

When request is bare "game design" or "what reviews are available": load `references/capability-catalog.md` and present the full domain-organized catalog of 61 capabilities.

### Autonomous Improvement

When asked to improve a game's retention, churn, or engagement: load `references/autonomous-improvement.md`. Inspect the real game, run relevant capabilities, make the smallest safe reversible improvement, verify, leave a measurement plan.

---

## Pipeline Mode

Full lifecycle orchestration: SCAFFOLD -> ASSETS -> DESIGN -> AUDIO -> QA ->
DEPLOY. Each phase can be entered independently. Before running a phase, load
`references/game-pipeline.md` for its full steps, gates, and engine handoffs.

### Entry Detection

| Request | Entry Phase |
|---------|-------------|
| make a game, new game | SCAFFOLD |
| generate assets, add sprites | ASSETS |
| add juice, particles, screen shake | DESIGN |
| add audio, background music | AUDIO |
| test game, visual regression | QA |
| deploy, ship, publish, iOS | DEPLOY |

### Phase 1: SCAFFOLD

Detect engine (Three.js, Phaser, or vanilla canvas). Delegate to the appropriate engine skill or scaffold from template. A folder with `ProjectSettings/ProjectVersion.txt` is a Unity project: switch to Unity mode.

### Phase 2: ASSETS

Route by asset type:

| Asset | Reference |
|-------|-----------|
| Choose engines or run a multi-stage game asset build using Planner | `references/nebula.md` |
| Collision hulls, LODs or lit previews with Hullyeah and Jolteon | `references/mesh-and-render.md` |
| Level blockouts and navigation with Caulker, procedural nature with Rootcause | `references/world-tools.md` |
| Vector decals or profiles with Clipen, tileable materials with hypbr | `references/vector-and-materials.md` |
| Mesh-derived 2.5D sprite stacks | `references/sprite-stacking.md` |
| Create or revise rigid props, modular kits and static GLB parts. Use Sculta for CSG cuts, extrusions, sweeps, assembly previews, transparent prop cutouts, simplification, part and group pivots, weighted normals, automatic UV0 and tangents, vertex colors and decal anchors | `references/forma.md` |
| Author UV seams or lightmaps, bake texture maps, or edit an existing Blender modifier stack | `references/blender-headless-pipeline.md` |
| Animate named GLB parts, build procedural rigs, solve authored IK or simulate a cape, skirt or hair with XPBD | `references/bonedry.md` |
| Sculpt, rig, animate, bake, or export an existing character | `references/blender-character-rigging.md` + `references/blender-headless-pipeline.md` |
| Find an existing 3D model or determine the asset workflow | `references/game-asset-generator.md` |
| Sprite, pixel art, tile | Load Sprite mode below |
| Image, texture, concept art | `references/fal-ai-image.md` |
| Image-derived environment, gaussian splat | `references/worldlabs.md` |
| Free assets, Sketchfab | `references/asset-sources.md` |
| Motion data, BVH, mocap | `references/motion-pipeline.md` |

### Phase 3: DESIGN

Add game feel: screen shake, particles, hit-stop, juice. Load `references/game-feel-patterns.md`. For React combat screens, load one file from the Combat Rendering and Animation table under Deep References. When dispatch pays, use a `general-purpose` worker that loads this skill and that reference.

### Phase 4: AUDIO

Web Audio API patterns, AudioManager, AudioBridge. Load `references/game-audio.md`.

### Phase 5: QA

Automated testing, visual regression, Playwright, canvas seams. Load `references/game-qa.md`. Every UI change also passes the console-game gate: `scripts/game-ui-check.py` with zero errors and the viewport, keyboard, gamepad, and sound checks in `skills/shared-patterns/console-game-ui.md`. Every release, renderer or content change, and frame-time regression also passes the game performance audit: load `references/game-perf-audit.md`, run `scripts/game-perf-check.py`, and measure its four parts (draw less, update less, load and allocate less, keep frames steady). Before a release, also run the matching checks in `references/game-release-audits.md` (netcode, accessibility, save data, determinism, crash telemetry, localization).

### Phase 6: DEPLOY

| Target | Reference |
|--------|-----------|
| GitHub Pages, Vercel, general | `references/deploy.md` |
| iOS via Capacitor | `references/capacitor-ios.md` |
| Promo video | `references/promo-video.md` |

---

## Sprite Mode

For a 3D model sliced into rotating 2.5D layers, load `references/sprite-stacking.md` and skip image generation.

AI sprite generation: portrait, portrait-loop, spritesheet, per-row animated
sheets. Load `references/game-sprite-pipeline.md` for the full pipeline.

### Quick Steps

1. **Detect format.** Portrait (single image), portrait-loop (idle animation), spritesheet (action set), per-row (multiple animations in rows).
2. **Select backend.** Load `references/backend-chain.md` for dispatch: Codex CLI primary, Gemini fallback.
3. **Select style.** Load `references/style-presets.md` for 9 era/hardware presets.
4. **Generate.** Follow the pipeline for the detected format.
5. **Post-process.** Background removal, palette quantization, sheet assembly.
6. **Validate.** Check dimensions, frame counts, transparency, color consistency.

---

## Phaser Mode

Phaser 3 2D game engine builds. Load `references/phaser-gamedev.md` for the
full methodology.

### Core Patterns

Load `references/core-patterns.md` for scene lifecycle, transitions, and input handling.

| Task | Reference |
|------|-----------|
| Scene lifecycle, transitions | `references/core-patterns.md` |
| TypeScript entry, Boot/Game skeletons | `references/build-scaffolds.md` |
| Arcade physics, collision | `references/arcade-physics.md` |
| Tilemaps, tile layers | `references/tilemaps.md`, `references/tilemaps-and-physics.md` |
| Screen shake, particles, hit-stop | `references/game-feel-patterns.md` |
| Polish scaffolds | `references/polish-scaffolds.md` |
| Animate scaffolds | `references/animate-scaffolds.md` |

---

## Unity Mode

Build, test, and inspect Unity projects from a terminal, with the `unity` CLI
or classic `Unity.exe -batchmode`. Load the reference that matches the task:

| Signal | Reference |
|--------|-----------|
| `unity` CLI install, version drift, JSON output, exit codes, editors, projects, Editor control, Hub CLI migration | `references/unity-cli.md` |
| Player build, compile check, tests, `-executeMethod`, CLI-to-Editor flags, project lock, parallel builds | `references/unity-batchmode-builds.md` |
| License errors, exit code 198, `No valid Unity Editor license found`, Personal entitlement, activation, CI seats | `references/unity-licensing.md` |

### Workflow

1. **Locate.** Find the folder that holds `ProjectSettings/ProjectVersion.txt`; it can sit below the repository root. Read `m_EditorVersion`.
2. **Probe.** Run `unity --version`, `unity editors -i --json`, and `unity license status --json`. Without the CLI, use classic `Unity.exe`; installing or upgrading software needs the user's OK.
3. **Pick the tool** from the table in `references/unity-batchmode-builds.md`.
4. **Warn before launching.** Batch runs can still bring Unity windows to the front, so tell the user before Unity starts on a desktop they are using, and group the runs.
5. **Run headless with `--timeout` and a log file:** `--log-file` for `unity build`, `-- -logFile <path>` for `unity run`; `unity test` logs to `<project>/Logs/Editor.log`. Check `unity editors running --json` first: one Editor per project folder.
6. **Read the result.** Branch on the exit code, then on `errors[0].code`, then on the log (`error CS`, `Build Finished, Result:`).
7. **On a license error,** follow `references/unity-licensing.md` before you retry. Signals: `Unity.exe` exit 198, or CLI exit 6 with 198 in `errors[0].message`.

---

## GM Mode

Evidence-to-live implementation for large GM programs (multi-system, multi-wave,
CPU-intensive). Load `references/gm-brilliant-implementation.md` for the full
methodology.
GM programs use the canonical registry, snapshot, and validator owned by
`gm-brilliant-implementation`; do not redefine that evidence and closure contract.

### Applicability Gate

GM mode applies only when: multiple interconnected game systems change, CPU
performance is a concern, or the implementation spans multiple deployment waves.
If the gate fails, route to quick, workflow, or the target project's skill.

### Key References

| Signal | Reference |
|--------|-----------|
| Stage contracts, checkpoints | `references/stage-contracts.md` |
| CPU systems harmony | `references/cpu-systems-harmony.md` |
| Quality gates | `references/quality-gates.md` |
| Workflow DAG (34 stages) | `references/workflow-dag.md` |

---

## Deep References

Load when the task needs detailed patterns, catalogs, or specifications.

### Design

| Signal | Reference |
|--------|-----------|
| 61 runnable capabilities | `references/capability-catalog.md` |
| Capability coverage matrix | `references/capability-matrix.md` |
| Maintenance or coverage audit only: upstream capability group to local reference | `references/capability-map.md` |
| Full diagnostic report format | `references/full-diagnostic.md` |
| Individual capability specs | `references/capabilities/*.md` (61 files) |
| VFX containment rules | `references/vfx-containment.md` |
| Menus, HUD, shop, settings, or other screen UI (load first) | `skills/shared-patterns/console-game-ui.md` (binding), then `skills/shared-patterns/ui-design-judgment.md` (game genre conventions win over web defaults), then `skills/frontend/frontend/references/distinctive-frontend-design-refs/game-ui-polish.md` |

### Pipeline

| Signal | Reference |
|--------|-----------|
| Full phase steps, entry detection, engine handoffs | `references/game-pipeline.md` |
| Local engine selection and multi-stage game asset jobs | `references/nebula.md` |
| Game asset generator | `references/game-asset-generator.md` |
| BoneDry for rigged props, procedural clips, cloth previews and optional engine handoffs | `references/bonedry.md` |
| Sculta (formerly Forma) for rigid game props, static GLB edits and finishing | `references/forma.md` |
| Fal.ai image generation | `references/fal-ai-image.md` |
| WorldLabs environments | `references/worldlabs.md` |
| Asset sources catalog | `references/asset-sources.md` |
| Motion pipeline | `references/motion-pipeline.md` |
| Blender headless builds, Blender upgrade, 5.3 features (bake, KTX2) | `references/blender-headless-pipeline.md` |
| Rigging and animating characters, creatures and weapons in Blender with an agent | `references/blender-character-rigging.md` |
| Game audio | `references/game-audio.md` |
| Game QA | `references/game-qa.md` |
| Release audits: netcode, accessibility, save data, determinism and replay, crash and error telemetry, localization | `references/game-release-audits.md` |
| Game performance audit: frame pacing, shader warmup, load time, asset size, vertex and GPU memory budgets, soak, mobile sustained, shading, overdraw, culling, resident drawing and batching, tilemaps, baked layers, animation culling, staggered updates, sleeping physics, catch-up simulation, dirty flags, spatial grids, allocations, pooling, chunk streaming, camera-local weather (three.js, Phaser, Pixi, Unity, Unreal 5) | `references/game-perf-audit.md` |
| Deploy targets | `references/deploy.md` |
| Capacitor iOS | `references/capacitor-ios.md` |

### Sprite

| Signal | Reference |
|--------|-----------|
| Full sprite pipeline | `references/game-sprite-pipeline.md` |
| Backend dispatch | `references/backend-chain.md` |
| Style presets | `references/style-presets.md` |
| Pixel art patterns | `references/pixel-art-sprites.md` |
| Output formats | `references/output-formats.md` |
| Prompt rules | `references/prompt-rules.md` |
| Background removal | `references/bg-removal-local.md` |
| Frame detection | `references/frame-detection.md` |
| Error catalog | `references/error-catalog.md` |

### Phaser

| Signal | Reference |
|--------|-----------|
| Full Phaser methodology | `references/phaser-gamedev.md` |
| Core patterns, scene lifecycle | `references/core-patterns.md` |
| Arcade physics | `references/arcade-physics.md` |
| Tilemaps and physics | `references/tilemaps-and-physics.md` |
| Game feel patterns | `references/game-feel-patterns.md` |
| Performance patterns | `references/performance.md` |

### Combat Rendering and Animation

Each file holds the workflow, hard rules, and its own loading table for `references/<slug>/`.

| Signal | Reference |
|--------|-----------|
| PixiJS, pixi.js, `@pixi/react`, 2D WebGL, GPU particles, normal map 2D, pixi filters, combat renderer | `references/pixijs-combat-renderer.md` |
| Rive, `@rive-app/react-canvas`, `.riv` files, skeletal or character animation, Spine, animation state machine, idle or hit reaction animation | `references/rive-skeletal-animator.md` |
| Combat effects, CSS particles, particle replacement, `effects.ts`, Framer Motion combat juice, CSS 3D card transforms, combat polish (no new deps) | `references/combat-effects-upgrade.md` |

### GM

| Signal | Reference |
|--------|-----------|
| Full GM methodology | `references/gm-brilliant-implementation.md` |
| Stage contracts | `references/stage-contracts.md` |
| CPU systems harmony | `references/cpu-systems-harmony.md` |
| Quality gates | `references/quality-gates.md` |
| Workflow DAG | `references/workflow-dag.md` |
| Anchor alignment | `references/anchor-alignment.md` |
