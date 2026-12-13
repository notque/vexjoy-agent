# BoneDry for game motion

Use [BoneDry 0.2.0](https://github.com/wrong-nebula/bonedry/tree/be28c17cebe86d4c6d7d508c2ac3c9a39c2efabc) for articulated props, 2D or 3D procedural rigs, IK and XPBD cloth previews. For a static pivot stop at [Sculta](forma.md). Use engine logic for interactive motion without a baked clip. Preserve project skeletons, hand weights, existing animation and review gates. Keep editable production rigs in [Blender](blender-character-rigging.md) and existing capture cleanup in the [motion pipeline](motion-pipeline.md).

## Setup

From the game project root, set the installed skill path. In PowerShell use:

```powershell
$tools = Join-Path $HOME '.codex/skills/game-dev/scripts'
node "$tools/bonedry.mjs" spec --core
```

In a POSIX shell use `tools="$HOME/.codex/skills/game-dev/scripts"`. Substitute the active runtime's skill folder. Run the launcher directly. It checks the project cache, local package and global PATH for the pinned JS and WASM. On a miss it fetches the exact commit with Git into `.tools/bonedry-be28c17cebe8`. Ignore that cache in version control. For offline use set `BONEDRY_HOME` to the matching checkout or its `npm` folder. Clear a stale override before automatic installation.

Node 18+ with WebAssembly runs on CPU. The 2.16 MB WASM and shallow checkout used about 26 MiB of disk together. Budget extra memory and storage for dense simulations. No Rust, GPU or cloud key is required for these examples. Use `spec --2d` for planar rigs, `spec --gamedev` for skinning and cloth and `spec --full` to check operator arguments.

## Animate a Sculta assembly

Save this as `gate.sculta`. Use separate visible parts with stable names. Start from an existing GLB if its nodes already represent the moving links.

```sculta
units("cm")
post = box(4,4,80) | move(-3,0,40)
panel = box(60,2,70) | move(30,0,40)
```

Save this as `gate.bd`. Sculta converts centimetres to glTF metres. BoneDry works in metres, Z up, angles in degrees. Declare the joint from its world anchor and axis even when the source has pivots.

```bd
rig = load() | rig_from_parts(root="post", name="gate")
  | joint("hinge", parent="post", child="panel", type="hinge", anchor=(0,0,0.4), axis=(0,0,1))
clip = rig | animate(name="open", duration=1, fps=30, loop=false)
  | actuate("hinge", from=0, to=75)
  | lint(swept_collision=true)
```

```sh
node "$tools/forma.mjs" eval --strict --scene --out gate.glb gate.sculta
node "$tools/bonedry.mjs" eval --in gate.glb --strict --deny-warnings --out open.glb --out open.png gate.bd
```

Inspect the JSON, eight-frame sheet and actual animation channels. Expect two links, one joint and 31 samples over one second. The post stays still as the panel rotates 75° about glTF Y. Check the hinge edge, full sweep, clearance, scale, materials and contact in the target engine. Keep source assets separate. Recheck hierarchy, UVs, pivots and collision bindings after conversion.

## Preview a cape

Save as `cape.bd`. Check the attachment name on the actual rig because an unknown link can fall back silently.

```bd
rig = biped_rig("pilot", res=24) | cloth_cape("cape", attach="chest", cols=5, rows=7)
clip = rig | animate(name="walk", duration=1, fps=30, loop=true)
  | walk_cycle() | cloth_sim(wind=(-1,0,0), substeps=8, iterations=6, collide_body=true)
```

```sh
node "$tools/bonedry.mjs" eval --strict --deny-warnings --out cape.glb --out cape.usda --out cape.png cape.bd
```

This preset produced 24 samples. Check actual times and loop closure. GLB interpolates up to eight cloth morph targets. Use USDA point samples for denser review. Inspect body penetration, attachment drift and folds between preview frames. Swept rigid checks do not certify cloth clearance.

Use supported cape, skirt, panel or hair grids. In this build `tear=true` and `self_collision=true` produced identical output to omitting them even under strict evaluation. For tearing, cloth self-contact or arbitrary garment draping use a validated project solver. Prove the requested effect in the exported artifact.

## Optional tools

Use the [local engine guide](nebula.md) for preflight and tested Planner requests. For conditioned props follow the [hull and render workflow](mesh-and-render.md).

- Use [Hullyeah](https://github.com/wrong-nebula/hullyeah) before rigging when a mesh needs convex collision proxies or LODs. Verify names and hulls after import. Use [Jolteon](https://github.com/wrong-nebula/jolteon) for lit renders when available.
- Sculta and BoneDry have separate MCP servers. Each exposes `eval`, `inspect`, `tx` and `export`. Pass files explicitly between them. For multi-engine jobs, [Planner](https://github.com/wrong-nebula/planner) exposes `achieve` and needs Python 3.10+ and the selected engine binaries. Check availability first. The direct examples need none of these optional tools.
