# Render performance audit

The standard render audit for every game. It covers five checks: per-pixel
shading, overdraw, GPU culling, GPU resident drawing, and memory allocations.
Run it before a release, after a renderer or content change, and whenever frame
time regresses.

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
- **Thresholds are defaults.** The pass bars below (40%, 3 and 6 layers, 30 s,
  5%) are defaults. A game may set its own budget in its `AGENTS.md`.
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

## Step 2: measure the five checks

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

### GPU resident drawing

The CPU should issue few draw calls, and the count should stay flat as content
grows.

| Engine | Measure | Usual fixes |
|---|---|---|
| three.js / R3F | `renderer.info.render.calls` per frame (set `renderer.info.autoReset = false` and call `renderer.info.reset()` once per frame when post-processing runs several passes) | `InstancedMesh` for repeated meshes; `BatchedMesh` for different geometries that share a material; merge static geometry; share materials so batches hold |
| Phaser / Pixi | WebGL draw calls from Spector.js; batch breaks between texture or blend-mode changes | Pack sprites into atlases; group display objects by texture and blend mode; avoid interleaving `Graphics` with sprites |
| Unity (URP) | Frame Debugger batch list; Rendering Debugger > GPU Resident Drawer stats; Profiler Rendering module (SetPass calls, batches) | Set GPU Resident Drawer to Instanced Drawing, keep SRP Batcher on, use Forward+ or Deferred+, and set BatchRendererGroup Variants to Keep All. Renderers fall back when they use `MaterialPropertyBlock`, non-default sorting, `OnBecameVisible`-style callbacks, or sit under an Animator |
| Unreal 5 | `stat RHI` (draw primitive calls); `stat scenerendering` (mesh draw commands) | Nanite for eligible static meshes; instanced static meshes (ISM/HISM) for repeated props; merge actors; keep material count per mesh low |

**Pass:** draw calls are recorded for the capture scene and stay roughly flat
when the count of a repeated object doubles.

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

## Step 3: report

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
| Memory allocations | <B/frame>, round-trip delta <%> | ... | yes/no | ... |
```

Store capture files with the game's other QA output.
