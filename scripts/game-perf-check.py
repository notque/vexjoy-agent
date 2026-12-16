#!/usr/bin/env python3
"""Flag game performance signals in source and project settings.

Static and stdlib only. Companion to the game performance audit
(skills/game/game-dev/references/game-perf-audit.md): draw less, update less,
load and allocate less, frame stability. Findings are signals, not measurements; the audit's
runtime pass measures them.

Scans .js .jsx .ts .tsx .mjs .vue .svelte (web), .cs and Unity YAML .asset
.prefab .unity files (Unity), .cpp .h .ini (Unreal), and shipped assets
(.png .jpg .jpeg .webp .glb .wav .aif .aiff) for size. Skips vendored, built, engine-cache, and
test files.

Errors (exit 1):
  alloc-in-frame     new math object or .clone() inside a per-frame callback
                     (useFrame, requestAnimationFrame, setAnimationLoop, ticker.add,
                     update/tick methods; named callbacks resolve in the same file)
  spawn-in-frame     game objects, meshes, or actors created per frame
  unity-frame-alloc  GetComponent, Find, LINQ, or new collections in Update
  urp-grd-path       GPU Resident Drawer on, but a renderer is not Forward+/Deferred+
Warnings (exit 1 only with --strict):
  culling-off        frustumCulled set to false
  uncapped-dpr       renderer pixel ratio follows devicePixelRatio uncapped
  mesh-in-loop       meshes built in a loop and no instancing anywhere in the scan
  point-shadow       shadow-casting point light (six shadow renders each)
  transmission       transmission material (extra full-scene pass)
  urp-grd-off        URP asset has the GPU Resident Drawer disabled
  urp-srp-batcher-off  URP asset has the SRP Batcher disabled
  urp-gpu-occlusion-off  GPU Resident Drawer on but GPU occlusion culling off
  ue-occlusion-off   r.AllowOcclusionQueries=0 in an Unreal config
  tiles-as-sprites   terrain tiles placed as sprites in a loop and no tilemap anywhere
  anim-cull-off      animation keeps ticking off screen (Unity AlwaysAnimate,
                     Unreal AlwaysTickPoseAndRefreshBones)
  no-physics-sleep   Matter or cannon-es world with sleeping never enabled
  timer-loop         simulation driven by setInterval (drifts; no catch-up)
  upload-in-frame    texture needsUpdate set every frame with no guard (GPU re-upload)
  n2-in-frame        nested loops over the same collection per frame (use a spatial grid)
  destroy-in-frame   objects destroyed per frame (pool instead)
  no-shader-warmup   three.js project never calls compileAsync/compile (first-use stutter)
  ui-state-in-frame  useState setter called per frame with no guard (re-renders every frame)
  audio-in-frame     new Audio() created per frame
  big-texture        image over 2048 px on a side or over 2 MB (images under 200 KB skipped)
  uncompressed-mesh  .glb over 1 MB with no Draco or meshopt compression
  uncompressed-audio .wav/.aiff over 1 MB shipped as-is

Suppress one line with a trailing `game-perf-ok: <rule> <reason>` comment.

Usage: game-perf-check.py PATH [PATH ...] [--strict] [--json]
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path

WEB_EXTS = {".js", ".jsx", ".ts", ".tsx", ".mjs", ".vue", ".svelte"}
CS_EXTS = {".cs"}
CPP_EXTS = {".cpp", ".h", ".hpp"}
UNITY_YAML_EXTS = {".asset", ".prefab", ".unity"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp"}
ASSET_EXTS = IMAGE_EXTS | {".glb", ".wav", ".aif", ".aiff"}
EXTS = WEB_EXTS | CS_EXTS | CPP_EXTS | UNITY_YAML_EXTS | ASSET_EXTS | {".ini"}
MAX_TEXTURE_SIDE = 2048
MAX_TEXTURE_BYTES = 2_000_000
MIN_IMAGE_PROBE_BYTES = 200_000  # smaller images are not read for dimensions
MAX_MESH_BYTES = 1_000_000
MAX_AUDIO_BYTES = 1_000_000
MESH_COMPRESSION = (b"KHR_draco_mesh_compression", b"EXT_meshopt_compression", b"KHR_meshopt_compression")
SKIP_DIRS = {
    "node_modules", "dist", "build", ".git", "coverage", "vendor", ".next", "out", "__pycache__",
    "Library", "Temp", "Logs", "obj", "Binaries", "Intermediate", "DerivedDataCache", "Saved",
}  # fmt: skip
TEST_NAME = re.compile(r"(\.test\.|\.spec\.|^test_|_test\.|Tests?\.cs$)")
MAX_ASSET_BYTES = 2_000_000
MAX_SCENE_BYTES = 20_000_000

# Per-frame callbacks. A call's first argument is the callback (inline or by
# name); a method or field named update/tick is a per-frame body itself.
WEB_CALL = re.compile(r"\b(?:useFrame|requestAnimationFrame|setAnimationLoop|ticker\.add)\s*\(")
WEB_METHOD = re.compile(
    r"^[ \t]*(?:(?:public|private|protected|override|async|static)\s+)*(?:update|tick)\s*"
    r"(?:\([^)]*\)\s*(?::\s*[^{;=]+?\s*)?\{|=\s*(?:async\s*)?(?:\([^)]*\)|\w+)\s*(?::\s*[^{;=]+?\s*)?=>\s*\{)",
    re.M,
)
ARROW_HEAD = re.compile(r"\s*(?::\s*[^=;{}]+?)?\s*=>\s*")
FUNC_HEAD = re.compile(r"(?:async\s+)?function\b\s*\*?\s*[\w$]*\s*(?=\()")
PARAMS_OPEN = re.compile(r"(?:async\s*)?\(")
SINGLE_PARAM = re.compile(r"(?:async\s+)?[A-Za-z_$][\w$]*(?=\s*=>)")
NAMED_ARG = re.compile(r"(?:this\.)?([A-Za-z_$][\w$]*)\s*[,)]")
CS_FRAME = re.compile(r"\bvoid\s+(?:Update|LateUpdate|FixedUpdate)\s*\(\s*\)\s*\{")
CPP_FRAME = re.compile(r"\bTick(?:Component)?\s*\(\s*float\b[^)]*\)\s*(?:override\s*)?\{")

ALLOC_WEB = re.compile(
    r"\bnew\s+(?:THREE\.|Phaser\.Math\.|PIXI\.)?"
    r"(?:Vector[234]|Matrix[34]|Quaternion|Euler|Color|Box[23]|Sphere|Ray|Raycaster|Plane|Frustum|Point|Rectangle)\s*\("
    r"|\.clone\(\s*\)"
)
SPAWN_WEB = re.compile(
    r"\bthis\.(?:add|physics\.add)\.\w+\s*\("
    r"|\bnew\s+(?:PIXI\.)?(?:Sprite|Graphics|Text|Container)\s*\("
    r"|\bnew\s+(?:THREE\.)?(?:Mesh|InstancedMesh|\w+Geometry|\w+Material)\s*\("
)
ALLOC_CS = re.compile(
    r"\bGetComponents?(?:InChildren|InParent)?\s*<|\bGameObject\.Find\w*\s*\(|\bFindObjects?(?:OfType|ByType)\b"
    r"|\.(?:Where|Select|OrderBy|OrderByDescending|ToList|ToArray|Any|First)\s*\("
    r"|\bnew\s+(?:List|Dictionary|HashSet|Queue|Stack)\s*<|\bnew\s+\w+\s*\[\s*[\w.]+\s*\]"
)
SPAWN_CS = re.compile(r"\bInstantiate\s*\(")
SPAWN_CPP = re.compile(r"\bSpawnActor\b|\bNewObject\s*<|\b(?:Static)?LoadObject\s*<|\bGetAllActorsOfClass\s*\(")

CULLING_OFF = re.compile(r"frustumCulled\s*(?:=\s*\{\s*|=\s*|:\s*)false")
UNCAPPED_DPR = re.compile(
    r"setPixelRatio\(\s*(?:window\.)?devicePixelRatio\s*\)|\bdpr=\{\s*(?:window\.)?devicePixelRatio\s*\}"
)
LOOP_OPEN = re.compile(r"\.(?:map|forEach)\s*\(|\bfor\s*\(")
MESH_MAKE = re.compile(r"<mesh\b|\bnew\s+(?:THREE\.)?Mesh\s*\(")
INSTANCING = re.compile(r"InstancedMesh|BatchedMesh|<Instances\b|<instancedMesh\b|<Merged\b|mergeGeometries")
POINT_SHADOW_JSX = re.compile(r"<pointLight\b[^>]*\bcastShadow\b")
POINT_LIGHT_VAR = re.compile(r"\b(\w+)\s*=\s*new\s+(?:THREE\.)?PointLight\s*\(")
TRANSMISSION = re.compile(r"\btransmission\s*[:=]\s*\{?\s*(?:0?\.\d*[1-9]|[1-9])|MeshTransmissionMaterial")

URP_GRD = re.compile(r"^\s*m_GPUResidentDrawerMode:\s*(\d+)", re.M)
URP_OCCLUSION = re.compile(r"^\s*m_GPUResidentDrawerEnableOcclusionCullingInCameras:\s*(\d+)", re.M)
URP_SRP = re.compile(r"^\s*m_UseSRPBatcher:\s*(\d+)", re.M)
URP_RENDER_MODE = re.compile(r"^\s*m_RenderingMode:\s*(\d+)", re.M)
UE_OCCLUSION_OFF = re.compile(r"^\s*r\.AllowOcclusionQueries\s*=\s*0\b", re.M)
TILE_MAKE = re.compile(r"\bthis\.add\.(?:image|sprite)\s*\(")
TILEMAP = re.compile(r"\b(?:make|add)\.tilemap\b|\bcreateLayer\s*\(|\bTilemap\b|CompositeTilemap")
PHYSICS_WORLD = re.compile(
    r"default\s*:\s*['\"]matter['\"]|\bMatter\.Engine\.create\s*\(|\bnew\s+(?:CANNON\.)?World\s*\("
)
PHYSICS_SLEEP = re.compile(r"\benableSleeping\b|\ballowSleep\b")
CANNON_IMPORT = re.compile(r"cannon(?:-es)?['\"]|\bCANNON\.")
TIMER_LOOP = re.compile(r"\bsetInterval\s*\(\s*(?:\(\)\s*=>\s*)?[\w.]*(?:update|step|tick|simulate)\w*", re.I)
TEXTURE_UPLOAD = re.compile(r"\b\w*(?:[Tt]exture|[Mm]ap)\.needsUpdate\s*=\s*true")
FOR_OF = re.compile(r"\bfor\s*\(\s*(?:const|let|var)\s+\w+\s+of\s+([\w.]+)\s*\)\s*\{|\b([\w.]+)\.forEach\s*\([^{]*?\{")
DESTROY_WEB = re.compile(r"\.destroy\s*\(\s*\)")
DESTROY_CS = re.compile(r"\bDestroy\s*\(")
ANIM_ALWAYS_CS = re.compile(r"cullingMode\s*=\s*AnimatorCullingMode\.AlwaysAnimate")
ANIM_ALWAYS_CPP = re.compile(
    r"VisibilityBasedAnimTickOption\s*=\s*EVisibilityBasedAnimTickOption::AlwaysTickPoseAndRefreshBones"
)
# Unity YAML class ID 95 is Animator; m_CullingMode 0 is AlwaysAnimate.
UNITY_ANIMATOR_DOC = re.compile(r"^--- !u!95 &", re.M)
UNITY_CULLING = re.compile(r"^\s*m_CullingMode:\s*(\d+)", re.M)
THREE_USE = re.compile(r"from\s+['\"]three['\"]|from\s+['\"]@react-three/fiber['\"]|\bWebGLRenderer\b")
SHADER_WARMUP = re.compile(r"\bcompileAsync\s*\(|\b(?:renderer|gl)\.compile\s*\(")
USE_STATE = re.compile(r"\[\s*\w+\s*,\s*(set[A-Z]\w*)\s*\]\s*=\s*(?:React\.)?useState\b")
AUDIO_NEW = re.compile(r"\bnew\s+Audio\s*\(")
SUPPRESS = re.compile(r"game-perf-ok:\s*([\w-]+)")

ERRORS = {"alloc-in-frame", "spawn-in-frame", "unity-frame-alloc", "urp-grd-path"}
# URP RenderingMode: 0 Forward, 1 Deferred, 2 Forward+, 3 Deferred+.
URP_GRD_PATHS = {"2", "3"}


@dataclass
class Finding:
    rule: str
    level: str
    path: str
    line: int
    text: str


def iter_files(paths: list[Path]):
    for root in paths:
        if root.is_file():
            if root.suffix in EXTS:
                yield root
            continue
        for p in sorted(root.rglob("*")):
            if p.suffix not in EXTS or not p.is_file():
                continue
            if any(part in SKIP_DIRS for part in p.relative_to(root).parts[:-1]):
                continue
            if TEST_NAME.search(p.name) or p.name.endswith(".min.js"):
                continue
            yield p


def line_of(text: str, pos: int) -> int:
    return text.count("\n", 0, pos) + 1


def match_end(text: str, open_pos: int, op: str = "{", cl: str = "}") -> int:
    """Index just past the bracket group that opens at text[open_pos].

    Skips brackets inside strings, template literals, and comments.
    """
    depth, i, n = 0, open_pos, len(text)
    while i < n:
        c = text[i]
        if c in "\"'`":
            q, i = c, i + 1
            while i < n and text[i] != q:
                i += 2 if text[i] == "\\" else 1
        elif text.startswith("//", i):
            i = text.find("\n", i)
            i = n if i < 0 else i
        elif text.startswith("/*", i):
            i = text.find("*/", i + 2)
            i = n if i < 0 else i + 1
        elif c == op:
            depth += 1
        elif c == cl:
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return n


def skip_ws(text: str, i: int) -> int:
    while i < len(text) and text[i].isspace():
        i += 1
    return i


def callback_span(text: str, pos: int, call_open: int | None) -> tuple[int, int] | None:
    """Body span of an inline function or arrow that starts at text[pos].

    An expression-bodied arrow spans to the end of the enclosing call.
    """
    i = skip_ws(text, pos)
    if m := FUNC_HEAD.match(text, i):
        brace = text.find("{", match_end(text, m.end(), "(", ")"))
        return (brace, match_end(text, brace)) if brace >= 0 else None
    if m := PARAMS_OPEN.match(text, i):
        j = match_end(text, m.end() - 1, "(", ")")
    elif m := SINGLE_PARAM.match(text, i):
        j = m.end()
    else:
        return None
    if not (a := ARROW_HEAD.match(text, j)):
        return None
    k = a.end()
    if k < len(text) and text[k] == "{":
        return k, match_end(text, k)
    if call_open is None:
        return None
    return k, match_end(text, call_open, "(", ")") - 1


def named_span(text: str, name: str) -> tuple[int, int] | None:
    """Body span of a function, arrow, or method named `name` in the same file."""
    n = re.escape(name)
    if m := re.search(rf"\bfunction\s+{n}\s*\(", text):
        brace = text.find("{", match_end(text, m.end() - 1, "(", ")"))
        return (brace, match_end(text, brace)) if brace >= 0 else None
    if m := re.search(rf"(?<![\w$.])(?:this\.)?{n}\s*=(?![=>])\s*", text):
        return callback_span(text, m.end(), None)
    if m := re.search(
        rf"^[ \t]*(?:(?:public|private|protected|async|static)\s+)*{n}\s*\([^)]*\)\s*(?::[^{{;]+)?\{{", text, re.M
    ):
        return m.end() - 1, match_end(text, m.end() - 1)
    return None


def web_frame_bodies(text: str) -> list[tuple[int, int]]:
    spans: set[tuple[int, int]] = set()
    for m in WEB_CALL.finditer(text):
        i = skip_ws(text, m.end())
        nm = NAMED_ARG.match(text, i)
        s = named_span(text, nm.group(1)) if nm else callback_span(text, m.end(), m.end() - 1)
        # A requestAnimationFrame callback is a loop only if it schedules itself again.
        if s and m.group(0).startswith("requestAnimationFrame") and "requestAnimationFrame" not in text[s[0] : s[1]]:
            continue
        if s:
            spans.add(s)
    for m in WEB_METHOD.finditer(text):
        spans.add((m.end() - 1, match_end(text, m.end() - 1)))
    return sorted(spans)


def brace_bodies(text: str, opener: re.Pattern[str]) -> list[tuple[int, int]]:
    """Spans for openers whose match ends at the body's '{'."""
    return [(m.end() - 1, match_end(text, m.end() - 1)) for m in opener.finditer(text)]


def image_size(p: Path) -> tuple[int, int]:
    """Width and height from a PNG or JPEG header; (0, 0) when unknown."""
    with p.open("rb") as f:
        head = f.read(64 * 1024)
    if head[:8] == b"\x89PNG\r\n\x1a\n" and len(head) >= 24:
        return int.from_bytes(head[16:20], "big"), int.from_bytes(head[20:24], "big")
    if head[:2] == b"\xff\xd8":
        i = 2
        while i + 9 < len(head) and head[i] == 0xFF:
            marker, seg = head[i + 1], int.from_bytes(head[i + 2 : i + 4], "big")
            if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
                return int.from_bytes(head[i + 7 : i + 9], "big"), int.from_bytes(head[i + 5 : i + 7], "big")
            i += 2 + seg
    return 0, 0


def glb_json(p: Path) -> bytes:
    """The JSON chunk of a binary glTF, or b"" when the header is not GLB."""
    with p.open("rb") as f:
        head = f.read(20)
        if len(head) < 20 or head[:4] != b"glTF":
            return b""
        return f.read(min(int.from_bytes(head[12:16], "little"), 8_000_000))


class Scan:
    def __init__(self) -> None:
        self.findings: list[Finding] = []
        self.files = 0
        self.code_files = 0
        self.bodies = 0
        self.has: set[str] = set()
        self.deferred: dict[str, list[Finding]] = {"instancing": [], "tilemap": [], "sleep": [], "warmup": []}
        self.grd_on: list[tuple[str, int]] = []
        self.non_plus_renderers: list[tuple[str, int, str]] = []

    def add(self, rule: str, path: Path, text: str, lines: list[str], pos: int, *, defer: str = "") -> None:
        n = line_of(text, pos)
        line = lines[n - 1] if 0 < n <= len(lines) else ""
        m = SUPPRESS.search(line)
        if m and m.group(1) == rule:
            return
        f = Finding(rule, "error" if rule in ERRORS else "warning", str(path), n, line.strip()[:120])
        (self.deferred[defer] if defer else self.findings).append(f)

    def in_frames(self, rule: str, pat: re.Pattern[str], spans, p: Path, text: str, lines) -> None:
        seen: set[int] = set()
        for start, end in spans:
            for m in pat.finditer(text, start, end):
                if m.start() not in seen:
                    seen.add(m.start())
                    self.add(rule, p, text, lines, m.start())

    def web(self, p: Path, text: str, lines: list[str]) -> None:
        spans = web_frame_bodies(text)
        self.bodies += len(spans)
        self.in_frames("alloc-in-frame", ALLOC_WEB, spans, p, text, lines)
        self.in_frames("spawn-in-frame", SPAWN_WEB, spans, p, text, lines)
        for pat, rule in ((CULLING_OFF, "culling-off"), (UNCAPPED_DPR, "uncapped-dpr"), (TRANSMISSION, "transmission")):
            for m in pat.finditer(text):
                self.add(rule, p, text, lines, m.start())
        for m in POINT_SHADOW_JSX.finditer(text):
            self.add("point-shadow", p, text, lines, m.start())
        for m in POINT_LIGHT_VAR.finditer(text):
            if s := re.search(rf"\b{re.escape(m.group(1))}\.castShadow\s*=\s*true", text):
                self.add("point-shadow", p, text, lines, s.start())
        if not self.deferred["warmup"] and (m := THREE_USE.search(text)):
            self.add("no-shader-warmup", p, text, lines, m.start(), defer="warmup")
        for flag, pat in (
            ("instancing", INSTANCING),
            ("tilemap", TILEMAP),
            ("sleep", PHYSICS_SLEEP),
            ("warmup", SHADER_WARMUP),
        ):
            if pat.search(text):
                self.has.add(flag)
        for m in LOOP_OPEN.finditer(text):
            window_end = text.find("\n", m.end())
            for _ in range(5):
                nxt = text.find("\n", window_end + 1) if window_end >= 0 else -1
                window_end = nxt if nxt >= 0 else len(text)
            if mm := MESH_MAKE.search(text, m.start(), window_end):
                self.add("mesh-in-loop", p, text, lines, mm.start(), defer="instancing")
            if mm := TILE_MAKE.search(text, m.start(), window_end):
                self.add("tiles-as-sprites", p, text, lines, mm.start(), defer="tilemap")
        for m in PHYSICS_WORLD.finditer(text):
            if "World" not in m.group(0) or CANNON_IMPORT.search(text):
                self.add("no-physics-sleep", p, text, lines, m.start(), defer="sleep")
        for m in TIMER_LOOP.finditer(text):
            self.add("timer-loop", p, text, lines, m.start())
        self.unguarded("upload-in-frame", TEXTURE_UPLOAD, spans, p, text, lines)
        self.in_frames("destroy-in-frame", DESTROY_WEB, spans, p, text, lines)
        if setters := USE_STATE.findall(text):
            ui_state = re.compile(rf"(?<![.\w$])(?:{'|'.join(map(re.escape, setters))})\s*\(")
            self.unguarded("ui-state-in-frame", ui_state, spans, p, text, lines)
        self.in_frames("audio-in-frame", AUDIO_NEW, spans, p, text, lines)
        self.nested_same(p, text, lines, spans)

    def unguarded(self, rule: str, pat: re.Pattern[str], spans, p: Path, text: str, lines) -> None:
        """Like in_frames, but an `if` earlier in the body counts as a dirty-flag guard."""
        for start, end in spans:
            for m in pat.finditer(text, start, end):
                if not re.search(r"\bif\s*\(", text[start : m.start()]):
                    self.add(rule, p, text, lines, m.start())

    def nested_same(self, p: Path, text: str, lines: list[str], spans) -> None:
        """Flag a loop over a collection nested inside a loop over the same collection."""
        for start, end in spans:
            for outer in FOR_OF.finditer(text, start, end):
                name = outer.group(1) or outer.group(2)
                body_end = match_end(text, outer.end() - 1)
                for inner in FOR_OF.finditer(text, outer.end(), min(body_end, end)):
                    if (inner.group(1) or inner.group(2)) == name:
                        self.add("n2-in-frame", p, text, lines, inner.start())
                        break

    def unity_asset(self, p: Path, text: str, lines: list[str]) -> None:
        if not text.startswith("%YAML"):
            return
        for doc in UNITY_ANIMATOR_DOC.finditer(text):
            nxt = text.find("\n--- ", doc.end())
            c = UNITY_CULLING.search(text, doc.end(), nxt if nxt >= 0 else len(text))
            if c and c.group(1) == "0":
                self.add("anim-cull-off", p, text, lines, c.start(1))
        if m := URP_GRD.search(text):
            if m.group(1) == "0":
                self.add("urp-grd-off", p, text, lines, m.start(1))
            else:
                self.grd_on.append((str(p), line_of(text, m.start(1))))
                if (o := URP_OCCLUSION.search(text)) and o.group(1) == "0":
                    self.add("urp-gpu-occlusion-off", p, text, lines, o.start(1))
        if (m := URP_SRP.search(text)) and m.group(1) == "0":
            self.add("urp-srp-batcher-off", p, text, lines, m.start(1))
        if "m_RendererFeatures" in text and (m := URP_RENDER_MODE.search(text)):
            if m.group(1) not in URP_GRD_PATHS:
                self.non_plus_renderers.append((str(p), line_of(text, m.start(1)), m.group(1)))

    def asset(self, p: Path, size: int) -> None:
        def flag(rule: str, msg: str) -> None:
            self.findings.append(Finding(rule, "warning", str(p), 1, msg))

        if p.suffix in IMAGE_EXTS:
            if size < MIN_IMAGE_PROBE_BYTES:
                return
            w, h = image_size(p)
            if max(w, h) > MAX_TEXTURE_SIDE or size > MAX_TEXTURE_BYTES:
                flag("big-texture", f"{w}x{h}, {size // 1024} KB; resize or ship as KTX2/Basis")
        elif p.suffix == ".glb" and size > MAX_MESH_BYTES:
            if not any(ext in glb_json(p) for ext in MESH_COMPRESSION):
                flag("uncompressed-mesh", f"{size // 1024} KB, no Draco or meshopt; run gltfpack or gltf-transform")
        elif p.suffix in {".wav", ".aif", ".aiff"} and size > MAX_AUDIO_BYTES:
            flag("uncompressed-audio", f"{size // 1024} KB; ship as Opus/Ogg/AAC")

    def file(self, p: Path) -> None:
        size = p.stat().st_size
        if p.suffix in ASSET_EXTS:
            self.files += 1
            self.asset(p, size)
            return
        if (p.suffix == ".asset" and size > MAX_ASSET_BYTES) or (
            p.suffix in UNITY_YAML_EXTS and size > MAX_SCENE_BYTES
        ):
            return
        self.files += 1
        text = p.read_text(encoding="utf-8", errors="replace")
        lines = text.splitlines()
        if p.suffix in WEB_EXTS | CS_EXTS | CPP_EXTS:
            self.code_files += 1
        if p.suffix in WEB_EXTS:
            self.web(p, text, lines)
        elif p.suffix in CS_EXTS:
            spans = brace_bodies(text, CS_FRAME)
            self.bodies += len(spans)
            self.in_frames("unity-frame-alloc", ALLOC_CS, spans, p, text, lines)
            self.in_frames("spawn-in-frame", SPAWN_CS, spans, p, text, lines)
            self.in_frames("destroy-in-frame", DESTROY_CS, spans, p, text, lines)
            for m in ANIM_ALWAYS_CS.finditer(text):
                self.add("anim-cull-off", p, text, lines, m.start())
        elif p.suffix in CPP_EXTS:
            spans = brace_bodies(text, CPP_FRAME)
            self.bodies += len(spans)
            self.in_frames("spawn-in-frame", SPAWN_CPP, spans, p, text, lines)
            for m in ANIM_ALWAYS_CPP.finditer(text):
                self.add("anim-cull-off", p, text, lines, m.start())
        elif p.suffix in UNITY_YAML_EXTS:
            self.unity_asset(p, text, lines)
        elif p.suffix == ".ini":
            for m in UE_OCCLUSION_OFF.finditer(text):
                self.add("ue-occlusion-off", p, text, lines, m.start())

    def finish(self) -> list[Finding]:
        for flag, found in self.deferred.items():
            if flag not in self.has:
                self.findings.extend(found)
        if self.grd_on:
            for path, n, mode in self.non_plus_renderers:
                msg = f"m_RenderingMode: {mode}; GPU Resident Drawer needs Forward+ (2) or Deferred+ (3)"
                self.findings.append(Finding("urp-grd-path", "error", path, n, msg))
        return self.findings


def scan(paths: list[Path]) -> list[Finding]:
    s = Scan()
    for p in iter_files(paths):
        s.file(p)
    return s.finish()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Flag game performance signals in source and settings.")
    ap.add_argument("paths", nargs="+", type=Path)
    ap.add_argument("--strict", action="store_true", help="fail on warnings too")
    ap.add_argument("--json", action="store_true", help="print findings as JSON")
    args = ap.parse_args(argv)

    missing = [p for p in args.paths if not p.exists()]
    if missing:
        print(f"error: not found: {', '.join(map(str, missing))}", file=sys.stderr)
        return 2

    t0 = time.monotonic()
    s = Scan()
    for p in iter_files(args.paths):
        s.file(p)
    findings = s.finish()
    elapsed_ms = round((time.monotonic() - t0) * 1000)
    errors = [f for f in findings if f.level == "error"]
    counts: dict[str, int] = {}
    for f in findings:
        counts[f.rule] = counts.get(f.rule, 0) + 1
    if args.json:
        summary = {"files": s.files, "frame_bodies": s.bodies, "elapsed_ms": elapsed_ms, "counts": counts}
        print(json.dumps({"summary": summary, "findings": [asdict(f) for f in findings]}, indent=2))
    else:
        for f in findings:
            print(f"{f.path}:{f.line}: {f.level}: {f.rule}: {f.text}")
        warns = len(findings) - len(errors)
        if s.code_files and not s.bodies:
            print("note: no per-frame bodies found; frame-allocation rules checked nothing", file=sys.stderr)
        print(
            f"game-perf-check: {len(errors)} error(s), {warns} warning(s) in {s.files} file(s), "
            f"{s.bodies} frame bodies, {elapsed_ms} ms; "
            "signal, not measurement; audit: skills/game/game-dev/references/game-perf-audit.md"
        )
    if errors or (args.strict and findings):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
