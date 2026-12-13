# Sprite stacking from rigid geometry

Use when a game needs horizontal slices that rotate together at runtime, such as a 2.5D vehicle or prop. For ordinary frame atlases and pixel characters use the [sprite pipeline](game-sprite-pipeline.md). Start with the [tool map](nebula.md) for other deliverables.

1. Use [Sculta](forma.md) to export a closed static scene. The [gate example](bonedry.md) supplies `gate.glb` before rigging. Use visible parts only. Preserve the original asset.
2. Run the command below from the project directory, setting the skill path as in the tool map. The script uses uv to isolate trimesh, NumPy and Pillow.
3. Open the RGBA strip and check the JSON dimensions. The gate at 100 pixels/metre produces 80 frames of 65 × 4 pixels in one 65 × 320 strip. For layer i, sample the rectangle starting at (0, i × height). Draw from bottom to top with nearest filtering, rotate every layer around the same pivot and offset each upward by i times the displayed layer pitch.
4. Verify the silhouette at several yaw angles and check thin features and holes. Increase sampling density for missing details. Reduce density or split oversized assets for the target's texture budget.

```powershell
uv run "$game/scripts/sprite_stack.py" gate.glb ./gate-stack --ppm 100 --color "#ecac43"
```

Use a new destination. This exporter produces flat, single-colour slices along glTF Y, with X/Z in the plane. It does not bake textures, animation or skinning. For moving pieces sample static poses into a shared coordinate frame and pad to consistent bounds before packing. Keep collision proxies and LOD helpers out of the input.

The [upstream sprite-stacking workflow](https://github.com/wrong-nebula/skills/tree/e7fd434/skills/sprite-stacking-stack) also describes Flareup. Its distribution was unavailable during verification. Do not assume installed VFX or simulate fracture by renaming a rigid clip. Use a project-approved destruction solver if required.
