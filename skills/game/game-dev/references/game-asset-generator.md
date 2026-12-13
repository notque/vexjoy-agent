# Game asset generation

## Choose an authoring or sourcing route

| Request | Load |
|---|---|
| Create collision proxies, lit renders, procedural worlds, vector profiles, tileable PBR maps or 2.5D stacks | [Local tool selection](nebula.md) |
| Author a static hard-surface prop, modular kit, proxy, or dimensioned variant | [Sculta (formerly Forma)](forma.md) |
| Rig named props, produce procedural motion or preview supported cloth | [BoneDry](bonedry.md) |
| Create organic geometry or modify an existing character rig | [Blender rigging](blender-character-rigging.md) and [headless Blender](blender-headless-pipeline.md) |
| Find a ready-made model or licensed art asset | [Asset sources](asset-sources.md) |
| Generate a volumetric environment or Gaussian splat | [World Labs](worldlabs.md) |
| Draw pixel-art sprites or tiles | [Pixel art](pixel-art-sprites.md) |
| Generate concept art, icons, or textures | [Image generation](fal-ai-image.md) |

Select by what must change. A request for a GLB can mean authoring a bracket, animating a character, or exporting a finished asset. For a hinged case, build the body and lid as named Sculta parts, set the lid pivot on the hinge, then use BoneDry for a clip or the engine for runtime controls.

## Generate and verify

Keep exported assets in `public/assets/` or the game's asset directory. For Sculta, keep the editable `.sculta` or existing `.forma` recipe and tool revision. For a hosted generator, save a `.meta.json` sidecar with the prompt, model, asset ID, and timestamp. Check the required credential is configured without printing its value. Download remote outputs while their URLs are valid, then verify the file has the expected format and a nonzero size. If a download is empty or corrupt, fetch a fresh URL from the provider or regenerate from the saved metadata.

| Asset | Generation steps |
|---|---|
| Volumetric environment | Upload a reference image to World Labs when available. Poll the job (typically 3–8 minutes), then download the SPZ, collider GLB, and panorama JPG. Follow the World Labs guide for Three.js orientation and collider raycasting. |
| 2D pixel art | Use the local canvas palette and sprite matrix from the pixel art guide. This route works offline. |
| Image or texture | Submit the job to fal.ai, poll its queue, and download the image. The image guide covers GPT Image 1.5 for transparency and Nano Banana 2 for speed. For chroma-key extraction, request a `#00FF00` background. |

Load the result in the target engine. Check scale, orientation, origin, material, silhouette, and the project's triangle budget. For an asset with collision or animation, exercise it in a representative scene.

## Phase 3: INTEGRATE

**Goal**: Load the generated asset into the game scene correctly.

**Core constraint**: Use `SkeletonUtils.clone()` -- never `.clone()` -- for animated models. Regular `.clone()` breaks skeleton bindings and leaves the model in a permanent T-pose. This is the single most common integration failure with rigged GLBs.

```javascript
import * as SkeletonUtils from 'three/addons/utils/SkeletonUtils.js';

// Load once, clone for each instance
loader.load('/assets/character.glb', (gltf) => {
  const instance = SkeletonUtils.clone(gltf.scene);
  scene.add(instance);
});
```

**GLB loading (Three.js).** The example preserves the authored origin. Configure a Draco decoder if the asset was compressed with Draco.
```javascript
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';

const loader = new GLTFLoader();
loader.load('/assets/model.glb', (gltf) => {
  const model = gltf.scene;
  scene.add(model);
});
```

**Gaussian Splat (World Labs)** -- see `references/worldlabs.md` for the `@sparkjsdev/spark` SplatMesh integration. The Y-axis flip and raycast direction inversion are required, not optional.

**Animation playback**:
```javascript
const mixer = new THREE.AnimationMixer(model);
const action = mixer.clipAction(gltf.animations[0]);
action.play();

// In animation loop:
mixer.update(deltaTime);
```

**Gate**: Asset visible in scene. No console errors. Animations play if applicable.


## Error Handling

### Error: "GLB loads but model is in T-pose"
Cause: Used `.clone()` instead of `SkeletonUtils.clone()` on a rigged model.
Solution: Replace `gltf.scene.clone()` with `SkeletonUtils.clone(gltf.scene)`. Import from `three/addons/utils/SkeletonUtils.js`.

### Error: "Gaussian Splat renders but objects fall through floor"
Cause: Raycast direction inverted after Y-axis flip on the SplatMesh.
Solution: Load `references/worldlabs.md` -- the fix is in the raycast inversion section.

### Error: "fal.ai request returns 401"
Cause: `FAL_KEY` missing or incorrectly formatted. fal.ai uses `Key $FAL_KEY` format (not Bearer).
Solution: Confirm `FAL_KEY` is in `~/.env`. Authorization header must be `Key <your-key>` -- not `Bearer <your-key>`.

### Error: "gltf-transform command not found"
Cause: `@gltf-transform/cli` not installed globally.
Solution: `npm install -g @gltf-transform/cli`
