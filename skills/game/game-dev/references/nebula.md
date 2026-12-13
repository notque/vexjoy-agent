# Nebula game tools

Pick only stages that add something to the requested deliverable. Work in a new project output directory. Keep original meshes, maps, rigs, source recipes and project validation gates. Use the engine's importer and inspect the result at gameplay distance.

| User intent | Start here | Next handoff |
|---|---|---|
| Vector sign, badge, closed outline | [Clipen](vector-and-materials.md) | Stop at SVG/PNG or extrude the generated profile in Sculta |
| Measured prop, pivot, assembly | [Sculta](forma.md) | Save named visual nodes as a scene GLB |
| Convex collision, static LOD chain | [Hullyeah](mesh-and-render.md) | Inspect hulls, scale and seams before rigging |
| Hinges, authored IK, cape study | [BoneDry](bonedry.md) | Check animation channels, contacts and hull parenting |
| Tileable PBR maps | [hypbr](vector-and-materials.md) | Bind maps after geometry conversion, verify channels and UVs |
| Studio view, contact sheet, lit still | [Jolteon](mesh-and-render.md) | Review framing and exposure separately from motion |
| Rooms, portals, traversability | [Caulker](world-tools.md) | Recheck collision and paths in the game |
| Trees, terrain, seeded surroundings | [Rootcause](world-tools.md) | Check budget, materials and scale before instancing |
| Layered 2.5D sprites from a mesh | [Sprite stacking](sprite-stacking.md) | Export visual geometry before hulls and rigging |
| Repeatable multi-engine dependency graph | [Planner](https://github.com/wrong-nebula/planner) below | Return the receipt and inspect every requested result |

## Discover and install

Use Python 3.10+ and the installed skill folder. In PowerShell:

```powershell
$game = Join-Path $HOME '.codex/skills/game-dev'
python "$game/scripts/nebula.py" doctor
```

Use the current runtime's equivalent path. On POSIX use `game="$HOME/.codex/skills/game-dev"` and `python3`. Doctor queries each local MCP command over stdio and locates the hypbr CLI. It reports unavailable tools individually. A listed tool still needs a real export check. For a missing dependency follow its linked setup steps, then retry the small fixture. Sculta and BoneDry have pinned local launchers that can work even if their global MCP commands are absent.

Planner 0.2.2 is optional. Install from [the tested source](https://github.com/wrong-nebula/planner/tree/6635236) with `uv tool install ./planner` after cloning and checking out that revision. Put the directory from `uv tool dir --bin` on PATH. Planner discovers engine commands separately. Use the **native Hullyeah MCP** for file-based plans. The WASM CLI still works directly with `--load`. See [mesh setup](mesh-and-render.md).

## Run an assembly

For multi-stage outputs, use a trusted local plan. Choose the two-engine gate fixture if only Sculta and BoneDry are installed. For hulls and a lit still use the four-engine assembly. Both fixtures contain the recipes.

```powershell
python "$game/scripts/nebula.py" run "$game/references/gate-plan.json" --output ./gate-build
python "$game/scripts/nebula.py" run "$game/references/assembly-plan.json" --output ./assembly-build
```

Use the returned product paths. The runner checks that each goal produced nonempty files within the output directory and verifies the SHA-256 receipts. For the assembly expect shape → hulls → motion → studio, a 75° gate clip and a 512 × 512 PNG. Check that each moving hull follows its own link. A still alone cannot establish playback.

For iterative work keep `wrong-planner --output ./build` running as a stdio MCP process and send the JSON as arguments to `achieve`. Duplicate requests inside that session can return an empty `ran` list with existing outputs. Each CLI run starts a new session. Planner supports Clipen, Sculta, Hullyeah, BoneDry, Jolteon and Rootcause. Run Caulker, hypbr and the sprite exporter separately. If the gateway fails, use direct commands in the linked guides and report the failing stage.
