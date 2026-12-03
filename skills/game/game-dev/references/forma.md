# Forma for static game geometry

Use Forma first when authoring rigid hard-surface props from profiles, dimensions, repeated holes, or clearances. Good candidates include vent covers, mounting brackets, machine housings, modular rails, and collision proxies. Keep the recipe so a change in slot count or panel width regenerates the asset. For an explicit stock asset request, use [asset sources](asset-sources.md). Use [Blender](blender-headless-pipeline.md) for organic sculpting, custom UVs, texture baking, authored pivots, and rigging.

## Detect, install and verify

From the **game project's root**, run the launcher from the same `game-dev` skill directory as this reference. It looks for the pinned project cache, a matching project npm package and a matching global npm installation on PATH. It verifies the JavaScript entry points and WASM. When missing, it fetches Git revision `d9683800e7fffa634376ed408e2159436e8dd10e` into `.tools/forma-d9683800e7ff` and runs its CLI. Subsequent builds reuse these files offline. The launcher does not change the project's npm dependencies or require global installation.

**PowerShell, installed Codex skill**

```powershell
$formaRunner = Join-Path $HOME '.codex/skills/game-dev/scripts/forma.mjs'
node "$formaRunner" spec
```

**macOS/Linux, installed Codex skill**

```sh
formaRunner="$HOME/.codex/skills/game-dev/scripts/forma.mjs"
node "$formaRunner" spec
```

For Claude use its installed `~/.claude/skills/game-dev/scripts/forma.mjs`. From a toolkit source checkout use the absolute path to `skills/game/game-dev/scripts/forma.mjs` in that checkout, keeping the game project as the working directory. A successful probe prints `Forma-Pipe` and the available operations. Use the same launcher for every command below.

| Resource | Requirement |
| --- | --- |
| Runtime | Node.js 18+ with built-in WebAssembly. Git and GitHub access are used only to obtain a missing copy. A compatible existing checkout or unpacked package also works offline: set `FORMA_HOME` to its root. An invalid override reports an error. |
| Disk and CPU | The pinned WASM is 922,361 bytes. A shallow project checkout occupied 14.3 MB of file data on Windows, including Git metadata. Allow extra space for output meshes and images. Generation and studio preview run on CPU. |
| Memory | On Windows with Node 22.17.1 the 198-triangle plate below used about 58 MiB peak process memory including Node, WASM, a GLB and a 512-pixel PNG. Complex booleans, larger meshes and larger renders need more. The pinned kernel defaults to 200,000 faces per part and 4,096 statements per script. Split oversized assemblies into parts. |
| Optional tools | Rust/Cargo builds the native CLI for projects that already maintain a native toolchain. Blender is required for `.blend` conversion (set `BLENDER_BIN` to the executable if necessary), rigging and baking. GPU, Blender, a paid service, API credentials, an MCP server and an HTTP worker are unnecessary for a strict GLB/PNG build. |

If Git or network access is unavailable, reuse the tested checkout through `FORMA_HOME`. If Node is unavailable and the project has the pinned native `forma` binary, run `forma spec` and use the same `eval` flags. A project-native build uses `cargo build --locked --release -p forma-cli` in the pinned checkout. If neither runtime is available, report the missing dependency and use the project's Blender modeling route when it can deliver the asset. An incompatible occupied cache directory is preserved so the user can inspect it.

## Build a plate

Save this recipe as `plate.forma`. It makes an 80 × 40 × 4 mm mounting plate with two 6 mm holes on 50 mm centers.

```forma
units("mm")
width = 80
_hole = cyl(3, 12, segs=16)
plate = box(width, 40, 4) | bevel(vertical, 2, segs=3)
  | cut(_hole, at=[(-25,0,0),(25,0,0)])
  | align_z0(0)
  | mat("steel", color=(0.3, 0.38, 0.45), metallic=0.8, roughness=0.4)
```

```sh
node "$formaRunner" eval --strict --json --out plate.glb --render plate.png plate.forma
```

Check the command's exit status and the JSON diagnostics for a watertight mesh, zero non-manifold edges, two through-openings (genus 2), and bounds of 80 × 40 × 4 mm. Review the four-view PNG and import the GLB in the target engine. Check triangle count, scale, orientation, pivot, material, and silhouette. Forma uses Z-up coordinates and exports glTF in meters with Y up. Keep collider assignment, lightmap UVs, animation, and LOD setup in the downstream asset pipeline.

## Assemblies and interactive edits

Name each visible part and pass `--scene` when exporting a multipart GLB. Prefix temporary cutters with `_`. The pinned Node CLI renders its accompanying PNG from the last part. For a complete assembly preview, run `node "$formaRunner" mcp` as a stdio MCP server and call `export` with `scene: true` and a PNG output path. Use `eval` to change geometry, `inspect` to check it, and `tx` to undo or roll back an experiment. The CLI alone supports repeatable builds.

Use the pinned [Forma authoring reference](https://github.com/wrong-nebula/forma/blob/d9683800e7fffa634376ed408e2159436e8dd10e/SKILL.md) for selectors, queries, transforms, and exports. Keep finished textured or skinned assets in their original authoring pipeline because importing them into Forma can discard their authored data.
