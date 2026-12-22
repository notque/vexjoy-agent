---
name: game-dev
description: "Game development with Sculta (Forma), BoneDry rigging, animation, XPBD cloth, rigid props and GLB edits, asset pipelines, AI sprites, BVH motion, live game iteration, Unity CLI and builds, game UI checks, and performance and release audits."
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
    - sprite stacking
    - convex collision hulls
    - nebula game tools
    - animate a hinged prop
    - XPBD cloth
    - decal anchor
    - polish the game
    - make it feel like a console game
    - game feel
    - make game
    - solid modeling and CSG
    - simplify generated prop mesh
    - multiplayer rooms
    - game quality scaling
    - mobile game controls
    - AI sprite
    - generate sprite
    - spritesheet pipeline
    - pixel art
    - bvh mocap
    - game qa
    - render audit
    - overdraw
    - gpu resident drawer
    - draw calls
    - game performance audit
    - frame pacing
    - shader warmup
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
    - unity.exe
    - editmode tests
    - playmode tests
    - hot reload game scenes
    - rootcause terrain
    - hinge pivot
    - parametric game prop
    - profile extrusion and pipe sweeps
    - named rigid parts and assembly previews
    - render performance audit
    - gpu performance audit
    - per-pixel shading
    - gpu culling
    - occlusion culling
    - gpu resident drawing
    - per-frame allocations
    - gc alloc
    - staggered npc updates
    - sleeping physics
    - catch-up simulation
    - dirty flags
    - spatial grid
    - chunk streaming
    - object pooling
    - unity batchmode
    - animated spritesheet
    - animation culling
    - follow our game rules
    - bring the game up to standard
    - in-game editor
    - game runtime inspection
    - asset size audit
  pairs_with:
    - frontend
    - workflow
  complexity: Comprehensive
  category: game-development
---

# Game development

Before you report, review one continuous sequence at normal speed with sound. Check setup, action, and consequence in live play and under a second condition, with explanatory overlays hidden.

## Rules for every game task

- **Make the movie.** Load `skills/shared-patterns/make-the-movie.md` before you design, build, or review a game, and answer its pre-completion questions for each build.
- **Console UI, never web UI.** Load `skills/shared-patterns/console-game-ui.md` before you touch any screen, then `skills/shared-patterns/ui-design-judgment.md`. Game conventions win over web defaults. Run `python3 scripts/game-ui-check.py <ui-dir>` and fix every error.
- **Real data.** Simulations and balance tests run on the game's real data. Facts about real people, teams, and places come from a cited source. Mark an item without a source as unverified.
- **Live work.** For playable prototypes, gameplay changes, scene editing, runtime debugging, controls, or multiplayer, load [Live game development](references/live-game.md) first. Start with one playable room and keep the session alive between small tested changes. Present a plan and wait for approval before a major core rewrite.

A folder with `ProjectSettings/ProjectVersion.txt` is a Unity project: use the Unity section.

## Assets

| Task | Reference |
|---|---|
| Choose engines, or run a multi-stage asset build with Planner | `references/nebula.md` |
| Collision hulls, LODs, and lit previews with Hullyeah and Jolteon | `references/mesh-and-render.md` |
| Level blockouts and navigation with Caulker, procedural nature with Rootcause | `references/world-tools.md` |
| Vector decals and profiles with Clipen, tileable materials with hypbr | `references/vector-and-materials.md` |
| Mesh-derived 2.5D sprite stacks | `references/sprite-stacking.md` |
| Rigid props, modular kits, and static GLB parts with Sculta (formerly Forma): CSG, extrusions, sweeps, assembly previews, simplification, pivots, normals, automatic UV0, decal anchors | `references/forma.md` |
| UV seams, lightmaps, texture bakes, Blender modifier stacks, headless Blender builds and upgrades | `references/blender-headless-pipeline.md` |
| Animate named GLB parts, procedural rigs, authored IK, XPBD cloth and hair | `references/bonedry.md` |
| Sculpt, rig, animate, or export an existing character, creature, or weapon in Blender | `references/blender-character-rigging.md` and `references/blender-headless-pipeline.md` |
| BVH mocap: contacts, blends, IK, TypeScript moves, clips baked into a GLB | `references/motion-pipeline.md` |

To generate an image through fal.ai, run `python3 skills/game/game-dev/scripts/fal_queue_image_run.py --model fal-ai/nano-banana-2 --prompt "..." --output out.png`. It reads `FAL_KEY`, polls the queue, and logs the cost. fal.ai wants `Authorization: Key`, not `Bearer`. World Labs wants a `WLT-Api-Key` header, and a splat takes 3-8 minutes.

To shrink a finished GLB, run `node skills/game/game-dev/scripts/optimize-glb.mjs in.glb out.glb`. It dedupes, prunes, resizes textures to 1024, and writes WebP and meshopt. It needs a global `@gltf-transform/cli`. With no output path, it overwrites the input.

## AI sprites

Load `references/game-sprite-pipeline.md` for portraits, idle loops, spritesheets, and per-row animation sets. It links the backend, style, prompt, grid, slicing, background, anchor, format, and error files.

1. Pick the mode, style preset, and grid. 4x4 is the reliable limit for one call.
2. Generate. Codex CLI goes first, then Nano Banana. Never add a paid fallback.
3. Read the verifier JSON, then look at the sheet. When the final is broken but the raw is right, fix post-processing; do not regenerate.

## QA and release

| When | Reference |
|---|---|
| Every UI change, visual regression, and generated scenes | `references/game-qa.md` |
| Before a release, after a renderer or content change, or on a frame-time regression | `references/game-perf-audit.md`, with `python3 scripts/game-perf-check.py <game-dir>` |
| Before a release: netcode, accessibility, save data, determinism, crash telemetry, localization | `references/game-release-audits.md` |

## Unity

| Task | Reference |
|---|---|
| `unity` CLI commands, JSON output, and exit codes | `references/unity-cli.md` |
| Batch builds, tests, and `-executeMethod` | `references/unity-batchmode-builds.md` |
| License errors and activation | `references/unity-licensing.md` |

1. **Find the project.** Look for `ProjectSettings/ProjectVersion.txt`, which may sit below the repo root, and read `m_EditorVersion`.
2. **Probe.** Run `unity --version`, `unity editors -i --json`, and `unity license status --json`. Installing or upgrading software needs the user's OK.
3. **Pick the tool** from the table in `references/unity-batchmode-builds.md`.
4. **Warn before you launch.** Batch runs can bring Unity windows to the front. Tell the user first on a desktop they are using, and group the runs.
5. **Run with `--timeout` and a log file:** `--log-file` for `unity build`, `-- -logFile <path>` for `unity run`. `unity test` logs to `<project>/Logs/Editor.log`. Check `unity editors running --json` first: one Editor per project folder.
6. **Read the result** in this order: exit code, `errors[0].code`, then the log (`error CS`, `Build Finished, Result:`).
7. **On a license error,** follow `references/unity-licensing.md` before you retry. Signals: `Unity.exe` exit 198, or CLI exit 6 with 198 in `errors[0].message`.
