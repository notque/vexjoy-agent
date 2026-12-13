# Sculta (formerly Forma) for rigid game assets

Start here for dimensioned solids, profiles, repeated details, proxies and supported edits to static meshes. Use the project's source recipe when available. A hinged case needs separate named parts with a pivot on the hinge. Sculta can author those parts and their pivots. For a baked hinge clip, send the named parts to [BoneDry](bonedry.md). For an interactive hinge driven by gameplay, use the engine. Use [Blender](blender-headless-pipeline.md) for sculpting, curated topology, hand-painted UVs, texture baking and editable production rigs. For ready-made assets see [asset sources](asset-sources.md).

For vector profiles, collision hulls, LODs, material maps, lit renders and multi-engine jobs see [local tool selection](nebula.md). For layered 2.5D sprites, [slice the visual mesh](sprite-stacking.md) before adding collision helpers.

## Detect, install and verify

Run the launcher from the **game project root**. The stable filename keeps existing scripts working. Use this PowerShell command for Codex.

```powershell
$formaRunner = Join-Path $HOME '.codex/skills/game-dev/scripts/forma.mjs'
node "$formaRunner" spec
```

For macOS or Linux use the installed skill path in your shell.

```sh
formaRunner="$HOME/.codex/skills/game-dev/scripts/forma.mjs"
node "$formaRunner" spec
```

For Claude use `~/.claude/skills/game-dev/scripts/forma.mjs`. From source use the absolute path to `skills/game/game-dev/scripts/forma.mjs`. Expect `Sculta-Pipe`. Run every build through that launcher.

- Install Node.js 18+ with WebAssembly. The launcher checks the project cache, project npm package and global npm installation on PATH. It verifies the JS entry points and WASM because several builds share the `sculta-3d` 0.4.6 version string.
- On a miss, Git fetches [the tested revision](https://github.com/wrong-nebula/sculta/tree/ad920b892b0e4db71b7876c4367418a1d02ffeca) into `.tools/sculta-ad920b892b0e`. Keep this cache out of version control. Subsequent builds run offline. To use a verified checkout or unpacked package, set `SCULTA_HOME` to its root. The legacy `FORMA_HOME` alias accepts the same Sculta build. Clear stale overrides before provisioning. Preserve an incompatible cache and point the override at a verified copy.
- Generation and preview run on CPU. The WASM is 1,897,135 bytes. Allow about 30 MiB for the shallow checkout including Git metadata. Allow extra disk for outputs and more RAM for complex booleans and large renders. Split large assemblies. Local GLB and PNG generation needs no GPU, API key or Blender install.
- If Node is unavailable, use a native build from the same revision (`cargo build --locked --release -p sculta-cli`, then `sculta spec`). If neither path works, report the missing prerequisite and use Blender when it can meet the deliverable. The optional `.blend` bridge requires Blender, located via `BLENDER_BIN` if needed.

## Build and check a prop

Save this as `plate.sculta`. Keep established `.forma` filenames where callers expect them. Use millimetres here, Z up. GLB converts to metres and Y up.

```sculta
units("mm")
width = 80
_hole = cyl(3, 12, segs=16)
plate = box(width, 40, 4)
  | cut(_hole, at=[(-25,0,0),(25,0,0)])
  | bevel(seam, 0.5, segs=3)
  | smooth(angle=45, weighted=true)
  | unwrap()
  | vcolor(color=(0.5,0.6,0.7))
  | decal_anchor("badge", size=(20,8), at=(0,0,2), normal=top)
  | pivot((-width/2,0,0))
```

```sh
node "$formaRunner" eval --scene --strict --critique --json --out plate.glb --render plate.png plate.sculta
```

1. Require `ok: true` and `boolean_approximate: false` in the JSON. Review `warnings` and critique findings. Check `WT=ok`, `NM=0`, genus 2, 80 × 40 × 4 mm and two 6 mm bores on 50 mm centres. The seam bevel rounds the cut edges. Review the four-view PNG and triangle budget.
2. Keep each visible part named. Prefix temporary cutters with `_`. Use `--scene` for both the complete GLB and the complete preview. Omitting it selects the last modified part. Check `clearance(a,b)` for intended contact, gaps and intersections. Test moving parts across their travel in the engine.
3. Inspect the imported asset at gameplay distance. Verify axes, scale, shading, slots and pivot by rotating the plate about its left edge. Keep the recipe and revision beside the build instructions. Rebuild one size variant and check the same invariants.

## Hinge a group

When several pieces rotate together, set one group pivot in world units. Export with `--scene`. A group pivot preserves child placement and allows mesh sharing. Use a part pivot for a piece that turns independently.

```sculta
units("cm")
panel = box(20, 1, 8) | group("gate", pivot=(-10,0,0))
knob = icosphere(1, subdiv=1) | move(8,-1.5,0) | group("gate")
```

Check the GLB parent at X = −0.10 m, the panel centre at 0 and knob centre at 0.08 m in world space. Rotate the parent in the engine. For round low-poly details, `icosphere` gives 20 × 4^subdiv triangles at levels 0–5.

## Recover from a failed build

- `CONTACT_CHECK_INCOMPLETE` means lint reached its 4,096-pair budget. Check the skipped count, split large assemblies into overlapping sections and verify critical interfaces with `clearance(a,b)`.
- `SCULTA_BOOLEAN_APPROXIMATE` means a Boolean needed a shifted tool. Even a watertight result can change fit. Check near-coincident faces, extend a through-cutter beyond both faces or give the parts the intended clearance, then rebuild with `--strict`. Use `--no-strict` only for diagnosis. After a permissive edit in MCP, undo or roll back to a clean checkpoint before exporting.
- For `WT=BAD`, check open edges (`B`), non-manifold vertices (`NMV`), winding (`CW`) and non-finite coordinates (`NaN`) even when `NM=0`. Use `solidify(t)` only when the design calls for thickness.
- Use `#` for comments and `//` for floor division. Batch exports validate extensions up front. For FBX, export GLB and convert downstream. Verify every requested output before replacing a working asset.
- Assign mesh edits back to a name (`lid = lid | move(0,0,5)`). For configurable spans, use `sum([20,40,20])` for total width and `len([20,40,20])` for the panel count.

## Finish only what the asset needs

- Place `pivot("base")` or `pivot((x,y,z))` last. Explicit pivots can cost mesh sharing. Use `inst` for repeated identical parts and verify the exported mesh count. Keep generated names like `bar_0` free. For three instances use `scale=[(1,2,1)]` for a shared XYZ scale or one tuple per instance. Use `rand(i, seed)` for reproducible variation.
- Use weighted smoothing on bevels and `unwrap()` for simple UV0 with tangents. Check `TEXCOORD_0`, `TANGENT` and `NORMAL` in the GLB. For spun metal see `spec --topic uv` for radial tangents. Check that the target material reads `COLOR_0` when using vertex colours.
- For a lower-detail rigid mesh, try `low = base | decimate(0.5)` on a copy. Compare triangle counts, thin walls, silhouette and vertex colors after export. Cuts, mirroring and decimation can retain `COLOR_0`. Verify it in the target engine.
- A decal anchor exports a projection frame in `asset.extras.sculta_decals`. The importer or engine must apply the actual decal. See `spec --topic scene`. Keep lightmap UVs, collision bindings, sockets and final LOD setup in the downstream pipeline.

## Preview a prop

The quad preview may replace views thinner than 8:1 with alternate isometrics. Request `--view front` or `--view right` to verify a thin edge. For an inventory cutout, use the pinned JS session's `exportViewPngBytes({scene:true, view:"iso", transparent:true, labels:false})` and save the returned bytes as PNG. These options belong to the JS API. Keep the labelled quad for QA.

## Edit an existing static GLB

Work on a copy. For one static mesh use `node "$formaRunner" mcp --root .` and call `eval` with `part = load("input.glb")`, then `inspect` and `export` to a new path. Use `tx` to roll back experiments. The Node MCP server preloads literal file paths. Use typed arguments and choose either a single `part` or `scene: true` for export. If the GLB requires Draco or meshopt, export an uncompressed copy first. In the JS API use `session.insertAsset("input.glb", bytes)` before `load`. Use native `load_scene("assembly.glb")` with scene export for separate named visual parts. By default it bakes transforms into geometry and restores identity parents. For rigid hinges use `load_scene("assembly.glb", frames=true)` to preserve parent axes and origins. This requires distinct named, mesh-free parents without scale, shear, reflection or GPU instancing. Edits stay in world coordinates. Verify child origins and reapply animation downstream. Handle lower LODs and collision nodes separately.

Compare UV0, embedded base-colour and emissive PNG/JPEG images and sampler settings before and after each edit. Inspect import warnings before editing. Sculta bakes `KHR_texture_transform` into UV0. Avoid applying it twice or calling `unwrap()` on a mapped atlas. Normal, occlusion and metallic-roughness maps are dropped, as are emissive images with a different transform from the base colour. Topology edits can invalidate mapping. Preserve original source scenes for external textures, additional UV sets, baked maps, skinning and animation. Rebind or rebake in the source pipeline when necessary.
