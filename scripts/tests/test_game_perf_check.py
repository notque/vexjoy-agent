"""Tests for scripts/game-perf-check.py (render performance audit signals)."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "game-perf-check.py"
_spec = importlib.util.spec_from_file_location("game_perf_check", SCRIPT)
assert _spec and _spec.loader
gpc = importlib.util.module_from_spec(_spec)
sys.modules["game_perf_check"] = gpc
_spec.loader.exec_module(gpc)

CLEAN_R3F = """\
import * as THREE from 'three';
const tmp = new THREE.Vector3();
await renderer.compileAsync(scene, camera);
export function Crowd({ count }) {
  useFrame((state, delta) => {
    tmp.set(0, 1, 0);
    ref.current.position.add(tmp);
  });
  return <instancedMesh args={[null, null, count]} />;
}
"""


def write(root: Path, rel: str, text: str) -> Path:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return p


def rules(findings) -> list[str]:
    return sorted(f.rule for f in findings)


def test_clean_r3f_passes(tmp_path):
    write(tmp_path, "src/Crowd.tsx", CLEAN_R3F)
    assert gpc.scan([tmp_path]) == []
    assert gpc.main([str(tmp_path), "--strict"]) == 0


def test_alloc_in_use_frame_is_error_with_line(tmp_path, capsys):
    write(
        tmp_path,
        "src/Ball.tsx",
        "const a = new THREE.Vector3();\nuseFrame(() => {\n  const v = new THREE.Vector3(1, 2, 3);\n  const q = ref.current.quaternion.clone();\n});\n",
    )
    findings = gpc.scan([tmp_path])
    assert [(f.rule, f.level, f.line) for f in findings] == [
        ("alloc-in-frame", "error", 3),
        ("alloc-in-frame", "error", 4),
    ]
    assert gpc.main([str(tmp_path)]) == 1
    assert "signal, not measurement" in capsys.readouterr().out


def test_alloc_outside_frame_and_named_raf_are_ignored(tmp_path):
    write(
        tmp_path,
        "src/loop.js",
        "function loop() { renderer.render(scene, camera); }\nrequestAnimationFrame(loop);\nconst m = new Matrix4();\n",
    )
    assert gpc.scan([tmp_path]) == []


def test_braces_in_strings_do_not_end_body(tmp_path):
    write(tmp_path, "src/a.ts", "useFrame(() => {\n  log('}');\n  const c = new Color();\n});\n")
    assert rules(gpc.scan([tmp_path])) == ["alloc-in-frame"]


def test_phaser_update_spawn_and_alloc(tmp_path):
    write(
        tmp_path,
        "src/GameScene.ts",
        "class GameScene {\n  create() { this.add.sprite(0, 0, 'bg'); }\n"
        "  update(time: number, delta: number): void {\n"
        "    this.add.image(10, 10, 'spark');\n"
        "    const v = new Phaser.Math.Vector2(1, 0);\n  }\n}\n",
    )
    findings = gpc.scan([tmp_path])
    assert [(f.rule, f.line) for f in findings] == [("alloc-in-frame", 5), ("spawn-in-frame", 4)]


def test_pixi_ticker_spawn(tmp_path):
    write(tmp_path, "src/fx.js", "app.ticker.add((t) => {\n  stage.addChild(new PIXI.Graphics());\n});\n")
    assert rules(gpc.scan([tmp_path])) == ["spawn-in-frame"]


def test_web_warnings(tmp_path):
    write(
        tmp_path,
        "src/Scene.tsx",
        "renderer.setPixelRatio(window.devicePixelRatio);\n"
        "<mesh frustumCulled={false} />\n"
        "<pointLight castShadow intensity={2} />\n"
        "<meshPhysicalMaterial transmission={1} />\n"
        "const lamp = new THREE.PointLight(0xffffff);\nlamp.castShadow = true;\n",
    )
    findings = gpc.scan([tmp_path])
    assert rules(findings) == ["culling-off", "point-shadow", "point-shadow", "transmission", "uncapped-dpr"]
    assert all(f.level == "warning" for f in findings)
    assert gpc.main([str(tmp_path)]) == 0
    assert gpc.main([str(tmp_path), "--strict"]) == 1


def test_capped_dpr_and_zero_transmission_pass(tmp_path):
    write(
        tmp_path,
        "src/ok.ts",
        "renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));\nmat.transmission = 0;\n",
    )
    assert gpc.scan([tmp_path]) == []


def test_mesh_in_loop_only_without_instancing(tmp_path):
    write(tmp_path, "src/Trees.tsx", "trees.map((t) => (\n  <mesh key={t.id} position={t.p} />\n));\n")
    assert rules(gpc.scan([tmp_path])) == ["mesh-in-loop"]
    write(tmp_path, "src/Rocks.tsx", "const rocks = new THREE.InstancedMesh(g, m, 100);\n")
    assert gpc.scan([tmp_path]) == []


def test_suppression(tmp_path):
    write(
        tmp_path,
        "src/a.ts",
        "useFrame(() => {\n  const v = new Vector3(); // game-perf-ok: alloc-in-frame runs once\n});\n",
    )
    assert gpc.scan([tmp_path]) == []


def test_unity_update_allocs_and_instantiate(tmp_path):
    write(
        tmp_path,
        "Assets/Scripts/Enemy.cs",
        "public class Enemy : MonoBehaviour {\n"
        "  void Awake() { rb = GetComponent<Rigidbody>(); }\n"
        "  void Update() {\n"
        "    var hp = GetComponent<Health>();\n"
        "    var near = targets.Where(t => t.alive).ToList();\n"
        "    Instantiate(spark);\n  }\n}\n",
    )
    findings = gpc.scan([tmp_path])
    assert [(f.rule, f.line) for f in findings] == [
        ("unity-frame-alloc", 4),
        ("unity-frame-alloc", 5),
        ("unity-frame-alloc", 5),
        ("spawn-in-frame", 6),
    ]


URP_ASSET = "%YAML 1.1\n--- !u!114 &1\nMonoBehaviour:\n  m_UseSRPBatcher: {srp}\n  m_GPUResidentDrawerMode: {grd}\n"
URP_RENDERER = "%YAML 1.1\n--- !u!114 &1\nMonoBehaviour:\n  m_RendererFeatures: []\n  m_RenderingMode: {mode}\n"


def test_urp_grd_on_with_forward_renderer_is_error(tmp_path):
    write(tmp_path, "Assets/Settings/PC_RPAsset.asset", URP_ASSET.format(srp=1, grd=1))
    write(tmp_path, "Assets/Settings/PC_Renderer.asset", URP_RENDERER.format(mode=0))
    findings = gpc.scan([tmp_path])
    assert [(f.rule, f.level, f.line) for f in findings] == [("urp-grd-path", "error", 5)]


def test_urp_forward_plus_passes_and_off_settings_warn(tmp_path):
    write(tmp_path, "Assets/Settings/PC_RPAsset.asset", URP_ASSET.format(srp=1, grd=1))
    write(tmp_path, "Assets/Settings/PC_Renderer.asset", URP_RENDERER.format(mode=2))
    assert gpc.scan([tmp_path]) == []
    write(tmp_path, "Assets/Settings/PC_RPAsset.asset", URP_ASSET.format(srp=0, grd=0))
    write(tmp_path, "Assets/Settings/PC_Renderer.asset", URP_RENDERER.format(mode=0))
    assert rules(gpc.scan([tmp_path])) == ["urp-grd-off", "urp-srp-batcher-off"]


def test_unreal_tick_spawn_and_occlusion_ini(tmp_path):
    write(
        tmp_path,
        "Source/Arena/Ring.cpp",
        "void ARing::Tick(float DeltaTime)\n{\n  Super::Tick(DeltaTime);\n  GetWorld()->SpawnActor<AFx>(FxClass);\n}\n",
    )
    write(tmp_path, "Config/DefaultEngine.ini", "[/Script/Engine.RendererSettings]\nr.AllowOcclusionQueries=0\n")
    assert rules(gpc.scan([tmp_path])) == ["spawn-in-frame", "ue-occlusion-off"]


def test_skips_vendored_built_and_engine_cache(tmp_path):
    bad = "useFrame(() => { const v = new Vector3(); });\n"
    for rel in ("node_modules/x/a.js", "dist/a.js", "Library/a.cs", "src/a.min.js", "src/a.test.ts"):
        write(tmp_path, rel, bad)
    assert gpc.scan([tmp_path]) == []


def test_json_output_and_missing_path(tmp_path, capsys):
    write(tmp_path, "src/a.ts", "useFrame(() => { const v = new Vector3(); });\n")
    assert gpc.main([str(tmp_path), "--json"]) == 1
    out = json.loads(capsys.readouterr().out)
    assert out["summary"]["counts"] == {"alloc-in-frame": 1}
    assert out["summary"]["files"] == 1
    assert gpc.main([str(tmp_path / "nope")]) == 2


def test_destructured_args_scan_the_real_body(tmp_path):
    write(
        tmp_path,
        "src/a.tsx",
        "useFrame(({ clock }, delta) => {\n  const v = new THREE.Vector3();\n});\n"
        "app.ticker.add(({ deltaTime }) => {\n  stage.addChild(new Sprite(tex));\n});\n",
    )
    assert [(f.rule, f.line) for f in gpc.scan([tmp_path])] == [("alloc-in-frame", 2), ("spawn-in-frame", 5)]


def test_named_callbacks_resolve_in_same_file(tmp_path):
    write(
        tmp_path,
        "src/main.js",
        "function animate() {\n  requestAnimationFrame(animate);\n  const v = new THREE.Vector3();\n}\n"
        "const step = (state, dt) => {\n  const q = new Quaternion();\n};\nuseFrame(step);\n"
        "const loop = function () {\n  const c = new Color();\n};\nrenderer.setAnimationLoop(loop);\n",
    )
    assert [(f.rule, f.line) for f in gpc.scan([tmp_path])] == [
        ("alloc-in-frame", 3),
        ("alloc-in-frame", 6),
        ("alloc-in-frame", 10),
    ]


def test_set_animation_loop_inline_and_class_field_update(tmp_path):
    write(
        tmp_path,
        "src/b.ts",
        "renderer.setAnimationLoop((t) => {\n  const m = new Matrix4();\n});\n"
        "class Hero {\n  update = (dt: number): void => {\n    const v = new Vector2();\n  };\n}\n",
    )
    assert [(f.rule, f.line) for f in gpc.scan([tmp_path])] == [("alloc-in-frame", 2), ("alloc-in-frame", 6)]


def test_expression_arrow_does_not_grab_next_block(tmp_path):
    write(
        tmp_path,
        "src/c.ts",
        "requestAnimationFrame(() => this.tick())\nfunction setup() {\n  const v = new Vector3();\n}\n",
    )
    assert gpc.scan([tmp_path]) == []


def test_frame_body_count_in_summary(tmp_path, capsys):
    write(tmp_path, "src/a.ts", "export const x = 1;\n")
    assert gpc.main([str(tmp_path), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["summary"]["frame_bodies"] == 0
    assert gpc.main([str(tmp_path)]) == 0
    assert "no per-frame bodies found" in capsys.readouterr().err


def test_urp_gpu_occlusion_off_warns_only_when_grd_on(tmp_path):
    asset = URP_ASSET.format(srp=1, grd=1) + "  m_GPUResidentDrawerEnableOcclusionCullingInCameras: 0\n"
    write(tmp_path, "Assets/Settings/PC_RPAsset.asset", asset)
    assert rules(gpc.scan([tmp_path])) == ["urp-gpu-occlusion-off"]
    write(tmp_path, "Assets/Settings/PC_RPAsset.asset", asset.replace("Cameras: 0", "Cameras: 1"))
    assert gpc.scan([tmp_path]) == []


def test_tiles_as_sprites_only_without_tilemap(tmp_path):
    write(
        tmp_path,
        "src/World.ts",
        "create() {\n  for (let y = 0; y < 40; y++) {\n    for (let x = 0; x < 40; x++) {\n"
        "      this.add.image(x * 16, y * 16, 'grass');\n    }\n  }\n}\n",
    )
    assert "tiles-as-sprites" in rules(gpc.scan([tmp_path]))
    write(tmp_path, "src/Map.ts", "const map = this.make.tilemap({ key: 'level' });\n")
    assert "tiles-as-sprites" not in rules(gpc.scan([tmp_path]))


def test_physics_sleep_matter_and_cannon(tmp_path):
    write(tmp_path, "src/config.ts", "export const config = { physics: { default: 'matter' } };\n")
    write(tmp_path, "src/phys.ts", "import * as CANNON from 'cannon-es';\nconst world = new CANNON.World();\n")
    assert rules(gpc.scan([tmp_path])) == ["no-physics-sleep", "no-physics-sleep"]
    write(tmp_path, "src/sleep.ts", "world.allowSleep = true;\n")
    assert gpc.scan([tmp_path]) == []


def test_unrelated_new_world_is_not_physics(tmp_path):
    write(tmp_path, "src/w.ts", "const w = new World(seed);\n")
    assert gpc.scan([tmp_path]) == []


def test_timer_loop(tmp_path):
    write(tmp_path, "src/loop.js", "setInterval(() => updateWorld(dt), 16);\nsetInterval(saveGame, 60000);\n")
    assert [(f.rule, f.line) for f in gpc.scan([tmp_path])] == [("timer-loop", 1)]


def test_upload_destroy_and_nested_loops_in_frame(tmp_path):
    write(
        tmp_path,
        "src/Swarm.ts",
        "class Swarm {\n  update(dt: number) {\n"
        "    scoreTexture.needsUpdate = true;\n"
        "    for (const a of this.bugs) {\n      for (const b of this.bugs) {\n        a.push(b);\n      }\n    }\n"
        "    this.dead.forEach((d) => { d.destroy(); });\n"
        "    mesh.instanceMatrix.needsUpdate = true;\n  }\n}\n",
    )
    assert [(f.rule, f.line) for f in gpc.scan([tmp_path])] == [
        ("upload-in-frame", 3),
        ("destroy-in-frame", 9),
        ("n2-in-frame", 5),
    ]


def test_nested_loops_over_different_collections_pass(tmp_path):
    write(
        tmp_path,
        "src/Hit.ts",
        "useFrame(() => {\n  for (const a of bullets) {\n    for (const b of enemies) {\n      hit(a, b);\n    }\n  }\n});\n",
    )
    assert gpc.scan([tmp_path]) == []


def test_unity_animator_culling_and_destroy(tmp_path):
    write(
        tmp_path,
        "Assets/Prefabs/Crowd.prefab",
        "%YAML 1.1\n--- !u!95 &100\nAnimator:\n  m_Enabled: 1\n  m_CullingMode: 0\n"
        "--- !u!95 &101\nAnimator:\n  m_CullingMode: 1\n--- !u!198 &102\nParticleSystem:\n  m_CullingMode: 0\n",
    )
    write(
        tmp_path,
        "Assets/Scripts/Fan.cs",
        "public class Fan : MonoBehaviour {\n  void Awake() { anim.cullingMode = AnimatorCullingMode.AlwaysAnimate; }\n"
        "  void Update() { if (done) Destroy(gameObject); }\n}\n",
    )
    assert [(f.rule, f.line) for f in gpc.scan([tmp_path])] == [
        ("anim-cull-off", 5),
        ("destroy-in-frame", 3),
        ("anim-cull-off", 2),
    ]


def test_unreal_always_tick_animation(tmp_path):
    write(
        tmp_path,
        "Source/Arena/Fan.cpp",
        "AFan::AFan() {\n  Mesh->VisibilityBasedAnimTickOption = EVisibilityBasedAnimTickOption::AlwaysTickPoseAndRefreshBones;\n}\n",
    )
    assert [(f.rule, f.line) for f in gpc.scan([tmp_path])] == [("anim-cull-off", 2)]


def test_guarded_upload_counts_as_dirty_flag(tmp_path):
    write(
        tmp_path,
        "src/Board.ts",
        "class Board {\n  update(s) {\n    if (s.sig === this.last) return;\n    this.texture.needsUpdate = true;\n  }\n}\n",
    )
    assert gpc.scan([tmp_path]) == []


def _png(w: int, h: int) -> bytes:
    return (
        b"\x89PNG\r\n\x1a\n"
        + b"\x00\x00\x00\rIHDR"
        + w.to_bytes(4, "big")
        + h.to_bytes(4, "big")
        + b"\x08\x06\x00\x00\x00"
    )


def _jpeg(w: int, h: int) -> bytes:
    app0 = b"\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
    sof = b"\xff\xc0\x00\x11\x08" + h.to_bytes(2, "big") + w.to_bytes(2, "big") + b"\x03" + b"\x00" * 9
    return b"\xff\xd8" + app0 + sof


def _glb(json_text: str, pad: int) -> bytes:
    body = json_text.encode()
    chunk = len(body).to_bytes(4, "little") + b"JSON" + body
    return b"glTF" + (2).to_bytes(4, "little") + (12 + len(chunk) + pad).to_bytes(4, "little") + chunk + b"\x00" * pad


def write_bytes(root: Path, rel: str, data: bytes) -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)


def test_image_size_reads_png_and_jpeg(tmp_path):
    write_bytes(tmp_path, "a.png", _png(4096, 512))
    write_bytes(tmp_path, "b.jpg", _jpeg(1024, 3000))
    assert gpc.image_size(tmp_path / "a.png") == (4096, 512)
    assert gpc.image_size(tmp_path / "b.jpg") == (1024, 3000)


def test_asset_size_rules(tmp_path):
    write_bytes(tmp_path, "public/sky.png", _png(4096, 4096) + b"\x00" * 250_000)
    write_bytes(tmp_path, "public/icon.png", _png(256, 256))
    write_bytes(tmp_path, "public/hero.glb", _glb('{"asset":{"version":"2.0"}}', 1_100_000))
    write_bytes(
        tmp_path,
        "public/arena.glb",
        _glb('{"extensionsUsed":["EXT_meshopt_compression"]}', 1_100_000),
    )
    write_bytes(tmp_path, "public/crowd.wav", b"RIFF" + b"\x00" * 1_100_000)
    write_bytes(tmp_path, "public/click.wav", b"RIFF" + b"\x00" * 1000)
    found = sorted((f.rule, Path(f.path).name) for f in gpc.scan([tmp_path]))
    assert found == [
        ("big-texture", "sky.png"),
        ("uncompressed-audio", "crowd.wav"),
        ("uncompressed-mesh", "hero.glb"),
    ]


def test_shader_warmup_global(tmp_path):
    write(
        tmp_path, "src/Scene.tsx", "import { Canvas } from '@react-three/fiber';\nexport const S = () => <Canvas />;\n"
    )
    assert rules(gpc.scan([tmp_path])) == ["no-shader-warmup"]
    write(tmp_path, "src/warm.ts", "await renderer.compileAsync(scene, camera);\n")
    assert gpc.scan([tmp_path]) == []


def test_ui_state_and_audio_in_frame(tmp_path):
    write(
        tmp_path,
        "src/Hud.tsx",
        "const [score, setScore] = useState(0);\n"
        "useFrame(() => {\n  setScore(score + 1);\n  sprite.setPosition(1, 2);\n  setStance(3);\n  new Audio('hit.mp3').play();\n});\n",
    )
    assert [(f.rule, f.line) for f in gpc.scan([tmp_path])] == [("ui-state-in-frame", 3), ("audio-in-frame", 6)]


def test_one_shot_raf_is_not_a_loop(tmp_path):
    write(
        tmp_path,
        "src/Stage.tsx",
        "const [ready, setReady] = useState(false);\nrequestAnimationFrame(() => setReady(true));\n"
        "requestAnimationFrame(() => {\n  const v = new Vector3();\n});\n",
    )
    assert gpc.scan([tmp_path]) == []


def test_shader_warmup_reported_once(tmp_path):
    for name in ("A", "B", "C"):
        write(tmp_path, f"src/{name}.tsx", "import { Canvas } from '@react-three/fiber';\n")
    assert rules(gpc.scan([tmp_path])) == ["no-shader-warmup"]
