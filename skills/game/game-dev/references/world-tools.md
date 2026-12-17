# Level blockouts and procedural worlds

Use [Caulker](https://github.com/wrong-nebula/caulker/tree/6b67119bb24fc5b664a3f96ece4084267888717a) for sealed rooms, doorways, stairs, layout previews and route checks. Use [Rootcause](https://github.com/wrong-nebula/rootcause/tree/3c993c50bb1ac86576d937660b1fc7a65131b9a1) for procedural trees, rocks, terrain, water, wind or biomes. See the [tool selection guide](nebula.md) for other tasks. Use [Sculta](forma.md) for individual rigid props placed in the level.

## Install and preflight

Run `caulker spec` and `rootcause spec` for the tools you need. On Windows use `caulker.cmd` if PowerShell restricts npm shims. Both operate on CPU without API keys. If missing, use clean checkouts of the linked commits.

- Caulker 0.3.0 needs Node 18+ for its bundled 302 KB WASM. From the checkout, run `npm pack --ignore-scripts`, then `npm install -g --offline --ignore-scripts ./caulker-3d-0.3.0.tgz`. For a project without global installs, run `node /path/to/caulker/bin/caulker.mjs` in place of `caulker`.
- Rootcause 0.1.0 needs Rust, a platform linker and Cargo dependency access to build. From the checkout, run `cargo build --release --locked -p rootcause-cli`. Use the resulting `target/release/rootcause` directly or place it on PATH (`rootcause.exe` on Windows, about 3.6 MB). Without Rust, the checkout includes a 1.85 MB WASM and a JS library for Node 18+. Import `RootcauseWasm` from `pkg/rootcause.mjs`, await `RootcauseWasm.init()`, call `engine.eval(source)` on the returned engine and save `engine.exportBytes("pine", "glb")`. The npm package provides no CLI.
- For MCP clients, the separate server commands are `caulker-mcp` and `rootcause mcp`. Direct commands below work without registering either.

## Verify a route

Use a fresh output directory. Save as `hall.caulk`. Match the project's player radius, standing height and step allowance in metres. Both tools author Z-up.

```caulk
nav(capsule_r=0.38, capsule_h=1.8, max_step=0.30, voxel=0.25)
lobby = room(8, 8, 4, wall=0.4, at=(0,0))
hall = attach(lobby, east, w=6, d=6, h=4, door_w=2, door_h=3)
spawn("entry", at=(0,0,0))
goal("exit", at=(7,0,0))
assert leaks == 0
assert reachable("entry","exit")
```

```sh
caulker eval --strict --glb hall.glb --render hall.png hall.caulk
```

Expect `LEAKS=0`, `invalid=0`, `islands=1` and a reachable 7 m route. In a scratch copy, changing `door_w` to 0.4 must fail strict evaluation. Stop on any failed assertion. Inspect the cutaway and test navigation with the actual player controller after adding props. The WASM CLI accepts unknown commands silently, so check outputs. Use native Caulker for `verify-map`.

## Grow a repeatable tree

Save as `pine.rcp`.

```rcp
pine = tree(species="scots_pine", age=0.88, height=15.0, seed=42)
```

```sh
rootcause eval pine.rcp --out glb,quad_png --out-dir world
```

Review `world/pine_quad.png` and `world/pine.glb`. The tested build reported 15,728 triangles with geometry hash `cac8ab4a1ead0a5d`. Record the recipe, version, seed and target. Check bounds, canopy clearance, foliage transparency and triangle budget before populating a scene. This example includes a skin without a wind animation. For wind or impostors inspect `rootcause spec` and verify playback or LOD transitions in the engine.

## Keep generated scenes stable

These rules apply to any scene built by code: Rootcause, Sculta, Geometry Nodes, or your own scripts.

- **Give each subsystem its own seed.** Paving, debris, foliage, and decay each start from a named seed or a child seed of one root. A shared random stream couples them: one extra draw in the gravel moves every later shard, leaf, and crack. Change a subsystem's seed only to change that subsystem.
- **Don't delete a draw because it looks unused.** A loop that only consumes random numbers can be holding later choices in place. Before you remove or reorder a draw, diff the output hash. If it changes, keep the draw or give the later code its own seed.
- **Keep shared inputs in one file that every builder reads.** For example, the stone and the glass both read one table of openings, and the floor and the tree both read one set of root curves. Never copy these values into each builder. When a shared input changes, rebuild every output that reads it, and record which outputs depend on which inputs.
- **Expose finished surfaces as queries.** After the floor is built, keep each piece's plane in a spatial index so later builders can ask for the height at a point. Debris, plants, and props then sit on the stone that was actually built, and a raised slab lifts everything placed on it.

## Place objects on the drawn surface

- **Sample the triangle you drew, not the formula.** On a coarse terrain grid, evaluating the height function again can disagree with the mesh by centimetres. Find the cell, pick its triangle, and interpolate that triangle's vertices.
- **Grow attached detail from the host mesh.** Pick moss, lichen, decals, and climbers from points inside the host's finished triangles, weighted by area and facing. Sink the base a few millimetres into the host. Never place them by a separate noise field that ignores the surface.
- **Check both ends of a long object.** Snapping the lowest vertex to the ground leaves the far end of a beam or bench in the air on a slope. Test the lowest points near each end. Then lower the object, or build visible support such as rubble under the gap.
- **Review contact from low and close.** Floating debris, moss that hangs clear, and a hard crease in the terrain show only at low camera heights and in motion. Render a short move at ground level before you accept a scene.

Use [mesh conditioning and rendering](mesh-and-render.md) on copies for static collision proxies or lit previews. Preserve source skins and foliage materials. Verify scales, transforms, collision and navigation in the target game after assembly.
