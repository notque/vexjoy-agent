# Game performance audit

The standard performance audit for every game, in four parts:

| Part | Checks |
|---|---|
| Draw less | Per-pixel shading, overdraw, GPU culling (frustum and occlusion), GPU resident drawing with texture atlases and batching, tilemaps for terrain, baking static layers, vertex budget and LOD, GPU memory budget |
| Update less | Animation culling, staggered NPC updates, sleeping physics bodies, catch-up simulation, dirty flags, spatial grids for nearby objects, audio voice budget |
| Load and allocate less | Memory allocations, object pooling, chunk streaming, camera-local weather, load time and asset size |
| Keep frames steady | Frame pacing and hitches, shader and pipeline warmup, main-thread and UI cost, long-session soak, mobile sustained performance |

Release checks that are not about speed (netcode, accessibility, save data,
determinism, crash telemetry, localization) live in `game-release-audits.md`.

Run it before a release, after a renderer, content, or simulation change, and
whenever frame time regresses. Mark a check `n/a (game)` when the game has no
such system, such as no NPCs or no weather.

## Rules

- **Measure, then fix.** The static scan (`scripts/game-perf-check.py`) finds
  signals in source and project settings. It cannot measure shading cost,
  overdraw, or allocations. Every check needs a runtime measurement from the
  engine's own tool.
- **Use one capture scene.** Pick the heaviest normal gameplay moment: full
  crowd, most effects, busiest camera. Record its name, resolution, device, and
  quality tier, and reuse it for every before/after pair.
- **Change one thing at a time.** For a frame-rate target, run the `workflow`
  skill's Hill Climb mode (`skills/process/workflow/references/hc-domain-playbooks.md`).
- **Keep the look.** A fix that changes what the player sees needs a
  side-by-side screenshot at gameplay distance. Gameplay timing, collision, and
  HUD readability never drop to buy frame time.
- **Record the GPU.** Log the WebGL renderer string
  (`WEBGL_debug_renderer_info`) or the engine's GPU name. GPU timings from a
  software renderer (SwiftShader, llvmpipe, a headless server) are invalid;
  counts (draw calls, layers, allocations) stay valid there.
- **Thresholds are defaults.** Every pass bar below (percentages, layer counts,
  seconds, hitch rates) is a default. A game may set its own budget in its `AGENTS.md`.
- **Mark gaps honestly.** Where an engine has no equivalent, write
  `n/a (engine)` in the report, not a pass.

## Step 1: run the static scan

```bash
python3 scripts/game-perf-check.py <game-dir>
python3 scripts/game-perf-check.py <game-dir> --json   # machine-readable
```

Fix or justify every error. Suppress one line with a trailing
`game-perf-ok: <rule> <reason>` comment. The scan reads only the direct body of
each per-frame callback, not the functions it calls, so a clean scan does not
clear the memory check.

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

### Per-pixel shading

Find whether the GPU is bound by fragment work, then find the costly shaders.

**Resolution test (all engines).** Capture GPU frame time at native resolution
and at half resolution per axis (a quarter of the pixels). If GPU time drops by
more than 40%, the frame is pixel-bound: fix shading and overdraw first.
Otherwise look at vertex, draw-call, and CPU cost.

| Engine | Measure | Usual fixes |
|---|---|---|
| three.js / R3F | Chrome Performance panel GPU track; `EXT_disjoint_timer_query_webgl2` where available; resolution test via `renderer.setPixelRatio` | Cap pixel ratio at 2 (`Math.min(devicePixelRatio, 2)`, R3F `dpr={[1, 2]}`); use `MeshLambertMaterial` or `MeshBasicMaterial` with baked light for background props; limit real-time lights touching each pixel; drop `transmission` and shadow-casting point lights; lower shadow-map size |
| Phaser / Pixi | Chrome GPU track; resolution test by halving the canvas size (Phaser `scale` width and height, Pixi `renderer.resize`) at the same zoom | Avoid full-screen filters (blur, glow, displacement) every frame; bake static filter results into textures; keep custom fragment shaders short |
| Unity (URP) | Frame Debugger per-draw shader and keywords; Profiler GPU module; Rendering Debugger material views | Simpler Lit variants (Simple Lit, Baked Lit) for distant props; limit additional per-pixel lights in the URP asset; strip unused keywords; use Forward+ for many lights |
| Unreal 5 | `stat gpu`, `ProfileGPU`, Shader Complexity view mode, Unreal Insights GPU track | Cut instruction count in hot materials; replace translucency with masked or dithered opacity; use material quality switches per scalability tier |

**Pass:** resolution test recorded; no shader in the top five GPU passes
exists only for a look the player can't see at gameplay distance.

### Overdraw

Count how many times each screen pixel gets shaded. Transparent layers,
particles, UI, and full-screen effects stack.

| Engine | Measure | Usual fixes |
|---|---|---|
| three.js / R3F | Overdraw pass: set `scene.overrideMaterial` to a `MeshBasicMaterial` with `transparent: true`, `blending: THREE.AdditiveBlending`, `depthTest: false`, `depthWrite: false`, and color `0x0a0a0a`, render once, and `readPixels` the frame: each layer adds 10 to a channel, so layers = value ÷ 10 (saturates near 25 layers). Average over the frame for the mean; take the 95th percentile of the player-focus area for the peak. Spector.js shows per-draw coverage | Sort opaque front to back (default); shrink particle quads to fit the visible pixels; alpha-test cutouts instead of blending; merge stacked full-screen post passes |
| Phaser / Pixi | Count full-screen and large transparent display objects in the capture scene; Spector.js frame capture | Remove hidden layers instead of setting `alpha` to 0; trim transparent padding from sprites and atlases; draw backgrounds opaque |
| Unity (URP) | Rendering Debugger > Rendering > Overdraw Mode; Scene view Overdraw draw mode | Tighter particle meshes (Mesh render mode or trimmed sprite outlines); fewer stacked UI canvases; opaque or alpha-clipped materials where possible |
| Unreal 5 | Quad Overdraw and Shader Complexity view modes | Particle cutouts (Niagara sub-UV cutout); fewer translucent layers; masked foliage instead of translucent |

**Pass:** in the capture scene, the average stays under 3 shaded layers per
pixel and no player-focus area exceeds 6. A game may set a stricter budget.

### GPU culling

Objects outside the view or hidden behind others must cost nothing.

| Engine | Measure | Usual fixes |
|---|---|---|
| three.js / R3F | `renderer.info.render.calls` with the camera facing a wall versus open view; frustum culling is on by default per object | Leave `frustumCulled` on; call `computeBoundingSphere()` after moving `InstancedMesh` instances so the whole batch culls correctly; split huge batches by region; portal or room visibility for interiors. WebGL has no built-in occlusion culling; a WebGPU renderer can cull in compute |
| Phaser | Display list count versus on-screen count; tilemap layers cull by default | Keep tilemap culling on (`setCullPadding` only as wide as needed); disable `visible` and `active` on off-screen objects; pool instead of hiding thousands |
| Pixi | Display object count versus visible count | Set `cullable = true` on world containers (children cull by default) and register the `CullerPlugin`, or call `Culler.shared.cull(stage, viewRect)` before rendering; give large containers a `cullArea` |
| Unity (URP) | Rendering Debugger > GPU Resident Drawer > occlusion stats; Frame Debugger draw count facing a wall versus open view | Turn on GPU Occlusion (URP asset or Universal Renderer, by version; needs the GPU Resident Drawer); bake occlusion culling for scenes where GPU occlusion is unsupported |
| Unreal 5 | `stat initviews` (frustum and occlusion culled primitives); `r.VisualizeOccludedPrimitives 1` | Keep occlusion queries on; Nanite for dense static meshes (GPU-driven culling); cull distance volumes for small props; HLODs for distance |

**Pass:** draw calls and GPU time drop sharply when the camera faces a wall;
no unseen region renders at full cost.

### GPU resident drawing, texture atlases, and batching

The CPU should issue few draw calls, and the count should stay flat as content
grows. Atlases and shared materials keep batches from breaking.

| Engine | Measure | Usual fixes |
|---|---|---|
| three.js / R3F | `renderer.info.render.calls` per frame (set `renderer.info.autoReset = false` and call `renderer.info.reset()` once per frame when post-processing runs several passes) | `InstancedMesh` for repeated meshes; `BatchedMesh` for different geometries that share a material; merge static geometry; share materials so batches hold |
| Phaser / Pixi | WebGL draw calls from Spector.js; batch breaks between texture or blend-mode changes | Pack sprites into atlases; group display objects by texture and blend mode; avoid interleaving `Graphics` with sprites |
| Unity (URP) | Frame Debugger batch list; Rendering Debugger > GPU Resident Drawer stats; Profiler Rendering module (SetPass calls, batches) | Set GPU Resident Drawer to Instanced Drawing, keep SRP Batcher on, use Forward+ or Deferred+, and set BatchRendererGroup Variants to Keep All. Renderers fall back when they use `MaterialPropertyBlock`, non-default sorting, `OnBecameVisible`-style callbacks, or sit under an Animator |
| Unreal 5 | `stat RHI` (draw primitive calls); `stat scenerendering` (mesh draw commands) | Nanite for eligible static meshes; instanced static meshes (ISM/HISM) for repeated props; merge actors; keep material count per mesh low |

**Pass:** draw calls are recorded for the capture scene and stay roughly flat
when the count of a repeated object doubles.

### Tilemaps for terrain

Terrain drawn as one sprite or mesh per tile costs a draw or display object per
tile.

| Engine | Measure | Usual fixes |
|---|---|---|
| Phaser | Display list size and draw calls with the whole level loaded | `this.make.tilemap` with tile layers; one tileset atlas per layer |
| Pixi | Display object count | `@pixi/tilemap` `CompositeTilemap`, or bake static ground into chunk textures |
| three.js / R3F | Draw calls over terrain | One merged or instanced mesh per terrain chunk; a heightmap mesh instead of tile meshes |
| Unity | Batches in the Frame Debugger | Tilemap with Tilemap Renderer in Chunk mode for static ground |
| Unreal 5 | `stat RHI` over terrain | Landscape, or Nanite or HISM for tile kits |

**Pass:** terrain draw calls do not grow with the number of tiles on screen.

### Baking static layers

Layers that never change, such as backgrounds, set dressing, and static lights
and shadows, should draw from one prepared texture or bake, not rebuild every
frame.

| Engine | Measure | Usual fixes |
|---|---|---|
| Phaser | Draw calls for background layers | Draw static layers once into a `RenderTexture` and show that |
| Pixi | Draw calls and object count for static containers | `cacheAsTexture()` on static containers (v8) |
| three.js / R3F | Light count and shadow cost | Bake lightmaps and ambient occlusion into textures; set `shadowMap.autoUpdate = false` and update shadows only when static casters move |
| Unity | Realtime lights and shadow casters | Baked or mixed lighting, static batching, occlusion bake |
| Unreal 5 | Shadow and lighting cost in `stat gpu` | Static or stationary lights with baked lighting where the look allows |

**Pass:** no static layer rebuilds or re-renders while the camera is still.

### Vertex budget and LOD

Pixels are not the only GPU cost. Dense meshes, skinned crowds, and shadow
passes multiply vertex work.

| Engine | Measure | Usual fixes |
|---|---|---|
| three.js / R3F | `renderer.info.render.triangles` in the capture scene | LOD (`THREE.LOD`, drei `<Detailed>`); simplify with `gltf-transform simplify` or `meshoptimizer`; impostor sprites for distant crowds; cheaper shadow casters |
| Phaser / Pixi | Vertex count in large meshes, ropes, and Graphics | Replace dynamic `Graphics` with baked textures; fewer mesh subdivisions |
| Unity | Rendering stats (Tris, Verts); Frame Debugger | LOD Groups; mesh simplification; GPU skinning; fewer shadow-casting meshes |
| Unreal 5 | `stat scenerendering`; triangle view modes | Nanite for static meshes; LODs and impostors for skinned crowds |

**Pass:** triangle count recorded for the capture scene and within the game's
budget; distant crowds use LOD or impostors.

### GPU memory budget

Running out of VRAM causes crashes on phones and texture thrashing everywhere.

| Engine | Measure | Usual fixes |
|---|---|---|
| three.js / R3F | `renderer.info.memory.textures`; sum of texture sizes (width x height x 4 x 1.33 for mips) | KTX2/Basis textures (`KTX2Loader`); cap texture size per quality tier; share textures; dispose unused render targets |
| Phaser / Pixi | Texture count and atlas sizes | Atlases no larger than the device limit; unload level textures between scenes |
| Unity | Memory Profiler (Graphics); Texture Streaming stats | ASTC/BC compression; mipmap streaming; lower max size per platform |
| Unreal 5 | `stat streaming`; `memreport -full` | Texture streaming pool size per device profile; virtual textures |

**Pass:** GPU memory in the capture scene stays under the budget of the
smallest target device.

### Memory allocations

Steady gameplay should allocate nothing per frame, and scene changes should
return memory to where it started.

| Engine | Measure | Usual fixes |
|---|---|---|
| three.js / R3F | Chrome Performance panel with Memory on: the JS heap should not sawtooth during 60 s of steady play; Memory panel allocation sampling for the source; `renderer.info.memory.geometries` and `.textures` before and after entering and leaving a scene three times | Reuse scratch `Vector3`/`Matrix4`/`Quaternion` at module scope; no `.clone()` or object literals in `useFrame`; call `dispose()` on geometry, material, texture, and render targets on teardown |
| Phaser / Pixi | Same Chrome Performance and Memory panels | Pool bullets, particles, and text (`group.get()` with `maxSize`); reuse `Phaser.Math.Vector2` scratch values; destroy textures created at runtime |
| Unity | Profiler CPU module GC Alloc column (0 B per frame in steady play); Memory Profiler snapshot diff across scene reload | Cache components in `Awake`; no LINQ, `string` concat, boxing, or `new` collections in `Update`; pool with `ObjectPool<T>`; non-alloc physics queries |
| Unreal 5 | Unreal Insights memory trace; `stat memory`; `memreport -full` before and after scene reload | No `SpawnActor`/`NewObject` in `Tick`; pool projectiles and effects; reserve `TArray` capacity; check GC hitches with `stat game` |

**Pass:** zero per-frame allocation in steady play (or a GC no more often than
once per 30 s on web); GPU and heap memory return within 5% of the start after
three scene round trips.

## Step 3: measure update less

Find per-frame CPU work that no player can see or feel. Capture the CPU frame
(Chrome Performance panel, Unity Profiler CPU module, Unreal Insights) in the
capture scene, then check each item.

| Check | Measure | Usual fixes | Pass |
|---|---|---|---|
| Animation culling | Animation cost with the crowd off screen versus on screen | Unity Animator `CullUpdateTransforms` or `CullCompletely`; Unreal `OnlyTickPoseWhenRendered` and Animation Budget Allocator; web: skip `mixer.update()` for objects outside the frustum | Off-screen animation costs near zero |
| Staggered NPC updates | Per-frame AI or pathing time with all NPCs active | Split NPCs into N groups and update one group per frame; lower the update rate with distance; keep the player and near NPCs every frame | AI time stays flat when the NPC count doubles, within the stagger budget |
| Sleeping physics bodies | Active versus sleeping body count at rest | Matter `enableSleeping: true`; cannon-es `world.allowSleep = true`; Unity and Unreal sleep by default, so don't wake bodies every frame by setting velocity or position | Bodies at rest sleep; physics time falls when the scene settles |
| Catch-up simulation | Simulation step count and result after a hidden tab, a long frame, or a slow device | Fixed timestep with an accumulator and a step cap; render with interpolation; on return from a long pause, catch up in bulk or advance by formula, not one frame at a time. Never drive the simulation with `setInterval` | Same simulation state after a 5 s stall as without it; no spiral of death |
| Dirty flags | Work done on a still frame: layout, text, textures, matrices | Recompute only when inputs change; three.js `matrixAutoUpdate = false` on static objects; set `needsUpdate` only after a real change; no React state updates per frame | A still frame does near-zero game-logic work |
| Audio voice budget | Active voices and Web Audio nodes during the loudest moment; nodes left after sounds end | Cap concurrent voices per sound type; reuse decoded `AudioBuffer`s; disconnect finished nodes; never `new Audio()` per play | Voice count stays under the cap; node count returns to baseline after the burst |
| Spatial grids for nearby objects | Time in collision, targeting, and proximity queries | A uniform grid or spatial hash rebuilt or updated incrementally; query neighbor cells only; Unity `Physics.OverlapSphereNonAlloc`; Unreal overlap queries | Query cost grows with nearby objects, not with all objects |

## Step 4: measure load and allocate less

| Check | Measure | Usual fixes | Pass |
|---|---|---|---|
| Memory allocations | See the Memory allocations section above | | |
| Object pooling | Allocations and GC during a combat or effects burst | Pool bullets, particles, damage numbers, and enemies; reset state on reuse; Phaser groups with `maxSize`; Unity `ObjectPool<T>` | Zero object creation during the burst once pools are warm |
| Chunk streaming | Load-time memory and hitch length when crossing the world | Split the world into chunks; load the ring around the player and unload behind; load on a worker or across frames; Unity Addressables; Unreal World Partition | Memory stays bounded across a full traversal; no hitch over the frame budget at chunk edges |
| Camera-local weather | Particle count and fill cost for rain, snow, or dust | Emit weather in a volume that follows the camera instead of over the whole map; cull it indoors; scale density with quality tier | Weather cost stays constant anywhere on the map |
| Load time and asset size | Time from launch to first interactive frame on a mid device and throttled network; download size | KTX2/Basis textures; Draco or meshopt meshes (`gltfpack`, `gltf-transform`); Opus/Ogg/AAC audio; load the first level only, stream the rest; code-split | First interactive frame under 5 s on the target device; no asset ships uncompressed without a reason |

## Step 5: keep frames steady

Average frame rate hides stutter. Measure the spread, not the mean.

**Web probe.** Run `skills/game/game-dev/scripts/frame-probe.js` during the
capture scene. Paste it into the DevTools console and call
`framePacingProbe(30)`, or run it from Playwright:

```js
const probe = fs.readFileSync('skills/game/game-dev/scripts/frame-probe.js', 'utf8');
const r = await page.evaluate(`${probe}; framePacingProbe(30)`);
```

It returns `medianMs`, `p99Ms`, `worstMs`, `hitchesPerMin` (frames over twice
the median), `heapMB`, and the GPU `renderer` string.

| Check | Measure | Usual fixes | Pass |
|---|---|---|---|
| Frame pacing and hitches | Probe or engine profiler over 30 s of the capture scene | Find each hitch in a trace and remove its cause: allocation bursts, sync loads, shader compiles, layout | `p99Ms` under 1.5x the frame budget; under 1 hitch per minute |
| Shader and pipeline warmup | Hitches the first time each effect, character, or material appears | three.js `renderer.compileAsync(scene, camera)` behind the loading screen; Unity `GraphicsStateCollection.WarmUp` (falls back to `ShaderVariantCollection.WarmUp`); Unreal PSO precaching and a bundled PSO cache | No hitch on first appearance of any effect in a fresh session |
| Main-thread and UI cost | Long tasks (over 50 ms) and React renders per second during play | No per-frame React state (drive HUD numbers through refs or the canvas); move pathfinding and AI to a Web Worker; avoid layout reads in the loop | No long tasks during play; HUD re-renders only when a value changes |
| Long-session soak | Heap, GPU memory, frame time, and node counts at minute 1 versus minute 30 of continuous play | Fix leaks found by heap snapshot diffs; dispose on scene exit; cap caches and logs | Each metric within 10% of minute 1 at minute 30 |
| Mobile sustained performance | Frame time over 10 minutes on a mid-range phone, unplugged | Dynamic resolution that reacts to frame time; lower default tier; cap at 30 or 60 fps instead of uncapped | Frame time at minute 10 within 15% of minute 1, or dynamic resolution holds the target |

## Step 6: report

Write one table per audit. Keep the capture-scene line so the next audit
compares like with like.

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

Store capture files with the game's other QA output.
