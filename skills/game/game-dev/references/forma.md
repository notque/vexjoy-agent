# Sculta (formerly Forma) for rigid game assets

Start here for dimensioned solids, profiles, repeated details, proxies and supported edits to static meshes. Use the project's source recipe when available. A hinged case needs separate named parts with a pivot on the hinge. Sculta can author those parts and their pivots. Animate the hinge in the engine or [Blender](blender-headless-pipeline.md). Use Blender for sculpting, curated topology, hand-painted UV layouts, texture baking, cloth and rigs. For ready-made assets see [asset sources](asset-sources.md).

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
- On a miss, Git fetches [the tested revision](https://github.com/wrong-nebula/sculta/tree/ab4ce566e70030c4bc5c538d2bee62ac70473282) into `.tools/sculta-ab4ce566e700`. Keep this cache out of version control. Subsequent builds run offline. To use a verified checkout or unpacked package, set `SCULTA_HOME` to its root. The legacy `FORMA_HOME` alias accepts the same Sculta build. Clear stale overrides before provisioning. Preserve an incompatible cache and point the override at a verified copy.
- Generation and preview run on CPU. The WASM is 1,752,806 bytes. The cache used about 22 MiB including Git metadata on Windows. Allow extra disk for outputs and more RAM for complex booleans and large renders. Split large assemblies. Local GLB and PNG generation needs no GPU, API key or Blender install.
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

1. Require success and inspect the JSON and critique findings. Check `WT=ok`, `NM=0`, genus 2, 80 × 40 × 4 mm and two 6 mm bores on 50 mm centres. The seam bevel rounds the cut edges. Review the four-view PNG and triangle budget.
2. Keep each visible part named. Prefix temporary cutters with `_`. Use `--scene` for both the complete GLB and the complete preview. Omitting it selects the last modified part. Check `clearance(a,b)` for intended contact, gaps and intersections. Test moving parts across their travel in the engine.
3. Inspect the imported asset at gameplay distance. Verify axes, scale, shading, slots and pivot by rotating the plate about its left edge. Keep the recipe and revision beside the build instructions. Rebuild one size variant and check the same invariants.

## Finish only what the asset needs

- Place `pivot("base")` or `pivot((x,y,z))` last. Explicit pivots can cost mesh sharing. Use `inst` for repeated identical parts and verify the exported mesh count. Use `rand(i, seed)` for reproducible variation.
- Use weighted smoothing on bevels and `unwrap()` for simple UV0 with tangents. Check `TEXCOORD_0`, `TANGENT` and `NORMAL` in the GLB. For spun metal see `spec --topic uv` for radial tangents. Check that the target material reads `COLOR_0` when using vertex colours.
- A decal anchor exports a projection frame in `asset.extras.sculta_decals`. The importer or engine must apply the actual decal. See `spec --topic scene`. Keep lightmap UVs, collision bindings, sockets and final LOD setup in the downstream pipeline.

## Edit an existing static GLB

Work on a copy. For one static mesh use `node "$formaRunner" mcp --root .` and call `eval` with `part = load("input.glb")`, then `inspect` and `export` to a new path. Use `tx` to roll back experiments. The Node MCP server preloads literal file paths. In the JS API use `session.insertAsset("input.glb", bytes)` before `load`. Use native `load_scene("assembly.glb")` with scene export for separate named visual parts. Check node names and world placement. Handle lower LODs and collision nodes separately.

Compare UV0, embedded base-colour and emissive PNG/JPEG images and sampler settings before and after each edit. A simple round trip can retain them. Topology edits can invalidate mapping. Preserve original source scenes for external textures, additional UV sets, baked maps, skinning and animation. Rebind or rebake in the source pipeline when necessary.
