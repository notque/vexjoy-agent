# Collision hulls and lit previews

Start at [engine selection](nebula.md). Use Hullyeah for static mesh conditioning, convex collision proxies and LOD variants. Skip it when the target engine's box or capsule already fits. Use Jolteon for lit stills and inspection sheets. Leave runtime collision and animation validation in the game engine.

## Install and check

- [Hullyeah 0.4.0](https://github.com/wrong-nebula/hullyeah/tree/da43dee73d5c20b9f2c15b2b71158d02223973be) ships a 925 KB WASM for Node 18+. In that checkout run `npm pack --ignore-scripts` then `npm install -g --offline --ignore-scripts ./hullyeah-3d-0.4.0.tgz`. Verify with `hullyeah spec`. The commands below use this CLI. On Windows use `hullyeah.cmd` if PowerShell blocks npm scripts.
- [Jolteon 0.1.0](https://github.com/wrong-nebula/jolteon/tree/211fdc43be42782a6597f5432a77b14f6e5b5b29) needs Rust and a linker to build (on Windows, MSVC Build Tools and Windows SDK). From that checkout run `cargo build --locked --release --bin jolteon --bin jolteon-mcp`. Put both programs from `target/release` on PATH and check `jolteon spec`. The CPU build needs no GPU.
- For Planner jobs that load files, build the native server in the Hullyeah checkout with `cargo build --locked --release --bin hullyeah-mcp`. Prefer this executable over the npm MCP shim. On Windows with binaries in `~/.local/bin`, set `$env:HULLYEAH_MCP_BIN = "$HOME/.local/bin/hullyeah-mcp.exe"` before starting Planner if PATH resolves the shim. Keep the npm CLI for the direct workflow.

## Test a named assembly

Work on a copy before rigging. Use the [Sculta](forma.md) scene export and the gate files from [BoneDry](bonedry.md). From the gate directory run `hullyeah inspect gate.glb`. The WASM CLI derives the asset key from the filename before its first dot. Use a simple local filename and match the key in the recipe.

Save as `gate.hull`:

```text
gate = gate | weld(eps=0.000001, preserve_parts=true) | decompose(max_hulls=2, max_verts=32, per_part=true)
```

```sh
hullyeah eval --strict --load gate.glb --out conditioned.glb --render conditioned.png gate.hull
node "$tools/bonedry.mjs" eval --in conditioned.glb --strict --deny-warnings --out hinged.glb --out hinged.png gate.bd
jolteon render gate.glb --backend cpu --mode fast --strict --sheet 4view --out gate-views.png
jolteon render hinged.glb --backend cpu --mode fast --out hinged-beauty.png
```

Set `$tools` as in the BoneDry guide. Stop after a failed command. For this untextured gate, split face vertices initially read as 48 boundary edges. A one-micrometre weld in metres gave `WT=ok`, zero boundary or non-manifold edges, two parts and two eight-vertex hulls. Check for intentional UV seams and hard edges before welding other meshes. Keep the original visual asset if conditioning damages its attributes.

- Verify `post` and `panel` remain separate. The BoneDry clip has two links and 31 samples. Hullyeah emitted `UCX_panel_01` and BoneDry attached `UCX_panel_00` to the panel. Match by part and inspect parenting instead of relying on suffix numbering. Check hull clearance throughout the hinge travel.
- For dense static assets insert `| lod(0.5,0.25)` before decomposition. Check `_LOD1` and `_LOD2` node names, silhouette and actual triangle counts. Set switching distances downstream.
- Require a successful Jolteon render, inspect exposure, clipping and visible object names, then open the PNG. The gate still should show only the two visual parts. A default still shows the rest pose. Inspect the BoneDry sheet and play the imported clip to check motion.
