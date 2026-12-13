# Vector profiles and PBR materials

Use [Clipen](https://github.com/wrong-nebula/clipen) for exact signage, badges, vector icons and closed 2D outlines. Use [hypbr](https://github.com/wrong-nebula/hypbr) for tileable material maps. Select only the needed stage from the [Nebula workflow](nebula.md). Keep an existing artist-authored material or rig intact when changing one feature.

## Vector to mesh

Save as `badge.clipen`. Run in a fresh project output directory.

```text
artboard(w=128,h=128,units="px",bg="#0d1b2a");
badge = circle(54,at=(64,64)) | fill("#f5b640");
```

```powershell
clipen.cmd eval --strict --svg badge.svg --png badge.png --forma badge.forma --size 128x128 badge.clipen
node "$HOME/.codex/skills/game-dev/scripts/forma.mjs" eval --scene --strict --critique --out badge.glb badge.forma
```

Use `clipen` in POSIX shells. Substitute the active runtime's skill path. Inspect SVG bounds, closed fills and the PNG at display size. Stop there for a flat decal. For physical relief, review the generated extrusion in metres and run [Sculta](forma.md). This fixture yields a 108 mm disc, 10 mm deep, with zero non-manifold edges. A painted inner circle can produce another solid overlapping the first. Model holes explicitly and check topology again. Confirm dimensions and materials after import.

## Material synthesis

```sh
hypbr atlas search "brushed metal"
hypbr atlas info brushed_stainless_steel
hypbr synth brushed_stainless_steel --size 256 --seed 42 --out maps --export gltf,unreal
hypbr verify maps/brushed_stainless_steel
```

Check the verification result, then inspect a repeated patch under grazing light. Match grain direction and UV repeats to the spec card's tile size (0.5 m here). Bind the maps from the appropriate `exports` subfolder after geometry edits. Use sRGB base color, linear normals and linear ORM (red occlusion, green roughness, blue metallic). Use OpenGL normals for glTF and the DirectX export for Unreal. Avoid a second green-channel flip. Check final UVs and tangents in the [mesh and render workflow](mesh-and-render.md). Save material ID, seed, resolution and wear settings with the asset.

## Setup on a fresh Windows machine

First check `clipen.cmd --version` and `hypbr --help`. Install missing tools from a directory outside the game. Use separate clean checkouts. Clipen 0.6.0 uses Node 18+ and a bundled 722 KB WASM. The optional MCP executable is `clipen-mcp`.

```powershell
git clone https://github.com/wrong-nebula/clipen.git clipen
git -C clipen checkout --detach c9d92b14ae34c35ffd7d5f10842fd93a5d9d482a
npm.cmd pack ./clipen --ignore-scripts
npm.cmd install -g --offline --ignore-scripts ./wrong-nebula-clipen-0.6.0.tgz
```

hypbr 1.1.0 needs Python 3.10+, NumPy and Pillow. Use uv for an isolated CPU install. Its environment used about 58 MiB plus a 239 MiB Git pack and working files. Use sparse checkout before populating the tree on Windows because the browser playground includes reserved `aux.webp` paths.

```powershell
git clone --no-checkout https://github.com/wrong-nebula/hypbr.git hypbr
git -C hypbr sparse-checkout set --cone --sparse-index hypbr examples tools tests .github playground/atlas
git -C hypbr checkout --detach 83a0cb859ad03324185632019402ba01ba31f242
uv tool install --editable ./hypbr
```

If the executable is missing from PATH, locate it with `uv tool dir --bin`. Keep the editable source directory. The CPU setup supports procedural synthesis and verification. Neural photo conversion requires optional dependencies and weights.
