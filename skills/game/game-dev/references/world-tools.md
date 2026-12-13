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

Use [mesh conditioning and rendering](mesh-and-render.md) on copies for static collision proxies or lit previews. Preserve source skins and foliage materials. Verify scales, transforms, collision and navigation in the target game after assembly.
