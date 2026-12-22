# Three.js WebGPU notes

Checked against three 0.186. The API moves with most releases: check the installed version's `build/three.webgpu.js` and `build/three.tsl.js` before you rely on a name.

## Setup

- Import the renderer, node materials, and `RenderPipeline` from `three/webgpu`. Import shader functions from `three/tsl`. Node materials are not exported from `three/tsl`.
- Call `await renderer.init()` before the first `render()`; without it, `render()` throws.
- `WebGPURenderer` falls back to a WebGL 2 backend by itself. Do not hand-write a `WebGLRenderer` fallback.
- GLSL `ShaderMaterial` does not work with this renderer. Use a node material.

## Silent bug: reassigning a TSL variable

TSL tracks method calls on nodes, not JavaScript assignment. A reassigned variable inside `If` gives wrong output with no error.

```js
// Wrong: the branch result is lost
let value = buffer.element(index).toFloat()
If(condition, () => { value = value.add(1.0) })

// Right: a mutable shader variable
const value = buffer.element(index).toFloat().toVar()
If(condition, () => { value.assign(value.add(1.0)) })

// Right: a simple conditional
const result = select(condition, a, b)
```

`.assign()` on a `.toVar()` copy does not write to the buffer. To update the buffer, call `buffer.element(index).assign(...)`. JavaScript operators (`+`, `*`) do not work on nodes; use `.add()` and `.mul()`.

## Limits

The default limits are 256 MiB for `maxBufferSize` and 128 MiB for `maxStorageBufferBindingSize`. For larger buffers, read `adapter.limits` first, then pass `requiredLimits` to the renderer. The device request fails if you ask for more than the adapter has.

## Renames

| Since | Old | New |
|---|---|---|
| r178 | `transformedNormalView`, `transformedNormalWorld` | `normalView`, `normalWorld` |
| r179 | `.label()` | `.setName()` |
| r181 | `PI2` | `TWO_PI` |
| r181 | `cache()` | `isolate()` |
| r183 | `PostProcessing` | `RenderPipeline` |
| r185 | `directionToColor()`, `colorToDirection()` | `packNormalToRGB()`, `unpackRGBToNormal()` |

```js
const pipeline = new THREE.RenderPipeline(renderer, pass(scene, camera)) // pass from three/tsl
pipeline.render() // in the loop, instead of renderer.render()
```
