# Motion pipeline

CPU-only BVH processing with numpy and scipy. The code is standalone because every `ai4animationpy` module imports `torch` at load time and its license is CC BY-NC 4.0 (non-commercial).

## Setup

Run from the repo root. The venv is gitignored.

```bash
python3 -m venv motion-pipeline-env
motion-pipeline-env/bin/pip install numpy scipy pygltflib Pillow
```

## Commands

Run each script with `motion-pipeline-env/bin/python`. `motion-pipeline.py` prints JSON to stdout and exits 1 with a message on stderr when it fails.

```bash
P="motion-pipeline-env/bin/python skills/game/game-dev/scripts/motion-pipeline.py"
$P import-bvh FILE --scale 0.01                 # cm to m for CMU and Mixamo files
$P extract-contacts FILE --bones LeftFoot RightFoot --height 0.1 --vel 0.5
$P decompose FILE --hip Hips                    # root trajectory plus per-joint Euler ZYX degrees
$P blend FILE_A FILE_B --alpha 0.5              # both clips need the same bone hierarchy
$P solve-ik FILE --chain Hips:LeftFoot --target 0.2,0.05,0.3 --frame 10   # FABRIK
```

`decompose` always truncates its output to the first 5 frames, even when you pipe it. For every frame, import `motion-pipeline.py` with `importlib` and call `load_bvh` and `decompose`, as `generate-move-ts.py` does.

## Generate a TypeScript move

```bash
motion-pipeline-env/bin/python skills/game/game-dev/scripts/generate-move-ts.py BVH roundhouse-kick \
  --contact-bones LeftToeBase RightToeBase LeftHand RightHand \
  --num-keyframes 12 --hip-bone Hips --output move.ts
```

- The output is a keyframe array and a `getRoundhouseKick(progress): MoveFrame` function that returns `{ attacker, defender, isImpact }`. Attacker offsets start at the origin and rotations are radians. The defender reaction is procedural, not captured.
- `--scale` defaults to 0.01.
- Without `--tracking-bone`, impact is the first run of 3 or more contact frames. A walk or idle clip has its feet down from frame 0, so `isImpact` is almost never true.
- With `--tracking-bone RightHand`, attacker offsets follow that bone, and impact is the point where its speed peaks and then drops. Use this for strikes.
- The script prints the trajectory range and impact window to stderr, and exits 1 if its structural check fails.

## Bake BVH clips into a GLB

```bash
motion-pipeline-env/bin/python skills/game/game-dev/scripts/bake-bvh-to-glb.py \
  --bvh walk.bvh --glb character.glb --out character-anim.glb --dry-run
```

It writes an idle clip and a one-stride walk clip (`--idle-clip` and `--walk-clip` set the names).
Mixamo and Sketchfab skeletons have non-identity bind rotations, so raw BVH rotations drop the body and splay the legs. The script applies the change from the bind pose instead: `bvh_frame * inv(bvh_bind) * glb_bind`. Keep that order in any new retargeting code.
