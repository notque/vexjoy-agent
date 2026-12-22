# Game performance audit

The audit has four parts: draw less, update less, load and allocate less, and keep frames steady.
Run it before a release, after a renderer, content, or simulation change, and when frame time regresses.
Release checks that are not about speed live in `game-release-audits.md`.

## Rules

- The static scan finds signals. It cannot measure shading cost, overdraw, or allocations, so every check also needs a runtime measurement from the engine's profiler.
- Use one capture scene: the heaviest normal gameplay moment. Record its name, resolution, device, and quality tier, and reuse it for every before and after pair.
- Change one thing at a time.
- A fix that changes the picture needs a side-by-side screenshot at gameplay distance. Never trade gameplay timing, collision, or HUD readability for frame time.
- GPU timings from a software renderer (SwiftShader, llvmpipe, a headless server) are invalid. Counts such as draw calls, layers, and allocations stay valid there.
- The pass bars below are defaults. A game may set its budget in its `AGENTS.md`.
- Write `n/a (game)` when the game has no such system and `n/a (engine)` when the engine has no equivalent. Neither is a pass.

## Step 1: run the static scan

```bash
python3 scripts/game-perf-check.py <game-dir>
python3 scripts/game-perf-check.py <game-dir> --json
```

Fix or justify every error. Suppress one line with a trailing `game-perf-ok: <rule> <reason>` comment.
The scan reads only the direct body of each per-frame callback, not the functions it calls, so a clean scan does not clear the memory check.

| Rule | Check | Signal |
|---|---|---|
| `alloc-in-frame` | Memory | `new` math objects (`Vector3`, `Matrix4`, `Color`, ...) or `.clone()` inside `useFrame`, inline `requestAnimationFrame`, `update()`/`tick()`, or ticker bodies |
| `spawn-in-frame` | Memory, draw | Game objects created per frame: `this.add.*` in Phaser `update`, `new Sprite`/`Graphics` in a Pixi ticker, `Instantiate` in Unity `Update`, `SpawnActor` in Unreal `Tick` |
| `unity-frame-alloc` | Memory | `GetComponent`, `Find`, LINQ, or `new List`/array inside `Update`, `LateUpdate`, or `FixedUpdate` |
| `culling-off` | Culling | `frustumCulled = false` or `frustumCulled={false}` |
| `uncapped-dpr` | Shading | `setPixelRatio(devicePixelRatio)` with no cap; shades up to 9x the pixels on a 3x phone |
| `mesh-in-loop` | Resident drawing | Meshes created in a loop while the project has no `InstancedMesh`, `BatchedMesh`, or `<Instances>` |
| `point-shadow` | Shading | A shadow-casting `PointLight`: six shadow renders per light per frame |
| `transmission` | Shading, overdraw | `MeshPhysicalMaterial` with `transmission`: an extra full-scene render pass |
| `urp-grd-off` | Resident drawing | URP asset has the GPU Resident Drawer disabled |
| `urp-grd-path` | Resident drawing | GPU Resident Drawer is on but a renderer uses Forward or Deferred, not Forward+ or Deferred+ |
| `urp-srp-batcher-off` | Resident drawing | URP asset has the SRP Batcher disabled |
| `urp-gpu-occlusion-off` | Culling | GPU Resident Drawer is on but GPU occlusion culling is off |
| `ue-occlusion-off` | Culling | `r.AllowOcclusionQueries=0` in an Unreal config |
| `tiles-as-sprites` | Tilemaps | `this.add.image`/`sprite` in a loop while the project has no tilemap |
| `anim-cull-off` | Animation culling | Unity Animator `AlwaysAnimate` (code or `m_CullingMode: 0` in a prefab or scene); Unreal `AlwaysTickPoseAndRefreshBones` |
| `no-physics-sleep` | Sleeping bodies | Matter (`default: 'matter'`, `Matter.Engine.create`) or cannon-es world with no `enableSleeping`/`allowSleep` anywhere |
| `timer-loop` | Catch-up simulation | `setInterval` drives an update, step, tick, or simulate function |
| `upload-in-frame` | Dirty flags | A texture's `needsUpdate = true` in a frame body with no `if` guard before it |
| `n2-in-frame` | Spatial grids | A loop over a collection nested in a loop over the same collection per frame |
| `destroy-in-frame` | Pooling | `.destroy()` (web) or `Destroy(` (Unity) per frame |
| `no-shader-warmup` | Shader warmup | A three.js project that never calls `compileAsync` or `compile` (reported once) |
| `ui-state-in-frame` | Main-thread and UI | A `useState` setter called in a frame body with no `if` guard before it |
| `audio-in-frame` | Audio voices | `new Audio()` created in a frame body |
| `big-texture` | Asset size, GPU memory | An image over 2048 px on a side or over 2 MB (images under 200 KB are not read) |
| `uncompressed-mesh` | Asset size | A `.glb` over 1 MB with no Draco or meshopt compression |
| `uncompressed-audio` | Asset size | A `.wav` or `.aiff` over 1 MB |

## Step 2: measure draw less

| Check | Measure | Pass |
|---|---|---|
| Per-pixel shading | GPU time at native and at half resolution per axis. A drop over 40% means the frame is pixel-bound: fix shading and overdraw first | Test recorded; no top-five GPU pass exists only for a look the player can't see at gameplay distance |
| Overdraw | Layers per pixel (three.js method below; engine overdraw view elsewhere) | Average under 3; no player-focus area over 6 |
| GPU culling | Draw calls facing a wall versus an open view | Calls and GPU time drop sharply at the wall |
| Resident drawing and batching | Draw calls in the capture scene | Roughly flat when the count of a repeated object doubles |
| Tilemaps | Terrain draw calls | Do not grow with tiles on screen |
| Baked static layers | Rebuilds while the camera is still | None |
| Vertex budget and LOD | Triangles in the capture scene | Within the game's budget; distant crowds use LOD or impostors |
| GPU memory | Sum of textures (width x height x 4 x 1.33 with mips) | Under the budget of the smallest target device |

**Three.js overdraw count.** Set `scene.overrideMaterial` to a `MeshBasicMaterial` with `transparent: true`, `blending: THREE.AdditiveBlending`, `depthTest: false`, `depthWrite: false`, and color `0x0a0a0a`.
Render once and call `readPixels`. Each layer adds 10 to a channel, so layers = value / 10. It saturates near 25 layers. Use the frame mean for the average and the 95th percentile of the player-focus area for the peak.

**Three.js draw calls with post-processing.** Set `renderer.info.autoReset = false` and call `renderer.info.reset()` once per frame, or the count covers only the last pass.

**Unity GPU Resident Drawer.** A renderer silently falls back when it uses `MaterialPropertyBlock`, non-default sorting, or `OnBecameVisible`-style callbacks, or sits under an Animator. Set BatchRendererGroup Variants to Keep All.

## Step 3: measure update less

| Check | Measure | Pass |
|---|---|---|
| Animation culling | Animation cost with the crowd off screen | Near zero |
| Staggered NPC updates | AI and pathing time at N and 2N NPCs | Flat, within the stagger budget |
| Sleeping physics | Sleeping versus active bodies at rest | Bodies sleep; physics time falls when the scene settles |
| Catch-up simulation | State after a 5 s stall or a hidden tab | Same state as without the stall |
| Dirty flags | Logic, layout, and upload work on a still frame | Near zero |
| Audio voices | Voices and audio nodes in the loudest moment and after it | Under the cap; nodes return to baseline |
| Spatial grids | Collision, targeting, and proximity query time | Grows with nearby objects, not all objects |

## Step 4: measure load and allocate less

| Check | Measure | Pass |
|---|---|---|
| Memory allocations | 60 s of steady play, then three scene round trips | 0 B per frame (web: at most one GC per 30 s); heap and GPU memory return within 5% |
| Object pooling | Object creation in a combat or effects burst | Zero once pools are warm |
| Chunk streaming | Memory and hitches across a full traversal | Memory bounded; no hitch over the frame budget at chunk edges |
| Camera-local weather | Particle count and fill cost | Constant anywhere on the map |
| Load time and asset size | Launch to first interactive frame on a mid device and throttled network | Under 5 s; no asset ships uncompressed without a reason |

## Step 5: keep frames steady

On web, run the probe during the capture scene. Paste it into the console and call `framePacingProbe(30)`, or run it from Playwright:

```js
const probe = fs.readFileSync('skills/game/game-dev/scripts/frame-probe.js', 'utf8');
const r = await page.evaluate(`${probe}; framePacingProbe(30)`);
```

It returns `medianMs`, `p99Ms`, `worstMs`, `hitchesPerMin` (frames over twice the median), `heapMB`, and the GPU `renderer` string.

| Check | Measure | Pass |
|---|---|---|
| Frame pacing | Probe or engine profiler over 30 s | `p99Ms` under 1.5x the frame budget; under 1 hitch per minute |
| Shader warmup | First appearance of each effect, character, and material in a fresh session | No hitch |
| Main thread and UI | Tasks over 50 ms; HUD renders per second | No long tasks; the HUD renders only when a value changes |
| Long-session soak | Heap, GPU memory, frame time, and node counts at minutes 1 and 30 | Each within 10% |
| Mobile sustained | Frame time at minutes 1 and 10 on an unplugged mid-range phone | Within 15%, or dynamic resolution holds the target |

## Step 6: report

Keep the capture line so the next audit compares like with like. Store capture files with the game's other QA output.

```markdown
Capture: <scene>, <resolution>, <device + GPU string>, <quality tier>, <build/commit>
Static scan: <errors> errors, <warnings> warnings (signal, not measurement)

| Check | Measured | Evidence | Pass | Top fix |
|---|---|---|---|---|
| Per-pixel shading | GPU <ms> native / <ms> half-res | <tool + capture file> | yes/no | ... |
| Overdraw | avg <x>, peak <x> | ... | yes/no | ... |
| GPU culling | calls <open> / <wall> | ... | yes/no/n/a (engine) | ... |
| GPU resident drawing | <draw calls>, <batches> | ... | yes/no/n/a (engine) | ... |
| Tilemaps | terrain calls <n> | ... | yes/no/n/a (game) | ... |
| Baked static layers | static rebuilds per still frame <n> | ... | yes/no/n/a (game) | ... |
| Animation culling | off-screen anim <ms> | ... | yes/no/n/a (game) | ... |
| Staggered NPC updates | AI <ms> at N and 2N NPCs | ... | yes/no/n/a (game) | ... |
| Sleeping physics | sleeping <n> / bodies <n> at rest | ... | yes/no/n/a (game) | ... |
| Catch-up simulation | state match after 5 s stall | ... | yes/no | ... |
| Dirty flags | still-frame logic <ms> | ... | yes/no | ... |
| Spatial grids | query <ms> at N and 2N objects | ... | yes/no/n/a (game) | ... |
| Memory allocations | <B/frame>, round-trip delta <%> | ... | yes/no | ... |
| Object pooling | allocations in burst <n> | ... | yes/no/n/a (game) | ... |
| Chunk streaming | peak memory, worst edge hitch <ms> | ... | yes/no/n/a (game) | ... |
| Camera-local weather | weather particles <n> | ... | yes/no/n/a (game) | ... |
| Vertex budget and LOD | triangles <n> | ... | yes/no | ... |
| GPU memory | texture MB <n> / budget <n> | ... | yes/no | ... |
| Audio voices | peak voices <n>, leftover nodes <n> | ... | yes/no/n/a (game) | ... |
| Load time and asset size | first frame <s>, download <MB> | ... | yes/no | ... |
| Frame pacing | p99 <ms>, hitches/min <n> | ... | yes/no | ... |
| Shader warmup | first-use hitches <n> | ... | yes/no | ... |
| Main-thread and UI | long tasks <n>, renders/s <n> | ... | yes/no | ... |
| Long-session soak | minute-30 deltas <%> | ... | yes/no | ... |
| Mobile sustained | minute-10 delta <%> | ... | yes/no/n/a (game) | ... |
```
