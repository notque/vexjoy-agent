# /// script
# requires-python = ">=3.10"
# dependencies = ["trimesh==5.2.5", "numpy>=1.26,<3", "pillow>=10,<14"]
# ///
"""Make bottom-up horizontal slice strips from unanimated, closed glTF solids."""

import argparse
import json
import math
import struct
from pathlib import Path


def check_source(path):
    with path.open("rb") as stream:
        magic, version, _, size, kind = struct.unpack("<4sIII4s", stream.read(20))
        if magic != b"glTF" or version != 2 or kind != b"JSON" or size > 32 * 1024 * 1024:
            raise ValueError("expected a GLB 2.0 asset")
        doc = json.loads(stream.read(size))
    if (
        doc.get("animations")
        or doc.get("skins")
        or any(p.get("targets") for mesh in doc["meshes"] for p in mesh["primitives"])
    ):
        raise ValueError("bake a static pose before slicing")
    if any("uri" in item for key in ("buffers", "images") for item in doc.get(key, [])):
        raise ValueError("use a self-contained GLB")
    if any(n.get("name", "").startswith("UCX_") or "_LOD" in n.get("name", "") for n in doc["nodes"]):
        raise ValueError("export the visual source without collision or LOD helpers")


def spans(lines, z):
    crossings = []
    for (x1, _, z1), (x2, _, z2) in lines:
        if (z1 <= z < z2) or (z2 <= z < z1):
            crossings.append(x1 + (z - z1) * (x2 - x1) / (z2 - z1))
    if len(crossings) % 2:
        raise ValueError("open slice contour, check mesh and sampling pitch")
    crossings.sort()
    return zip(crossings[::2], crossings[1::2], strict=True)


def main():
    import trimesh
    from PIL import Image, ImageColor

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("out", type=Path, help="new directory for stack.png and stack.json")
    parser.add_argument("--ppm", type=int, default=64, help="pixels per metre")
    parser.add_argument("--color", default="#ecac43")
    args = parser.parse_args()
    check_source(args.source)
    if args.ppm <= 0:
        parser.error("ppm must be positive")
    scene = trimesh.load_scene(args.source)
    meshes = list(scene.dump())
    for mesh in meshes:
        mesh.merge_vertices(merge_tex=True, merge_norm=True)
        if not mesh.is_watertight:
            parser.error("open mesh, check watertightness before slicing")
    (x, y, z), (right, top, back) = scene.bounds
    pitch = 1 / args.ppm
    width, layers, depth = [max(1, math.ceil(round(float(d / pitch), 5))) for d in (right - x, top - y, back - z)]
    if max(width, depth * layers) > 16384 or width * depth * layers > 16_777_216:
        parser.error("atlas exceeds limits, lower --ppm")
    strip = Image.new("RGBA", (width, depth * layers))
    color = ImageColor.getcolor(args.color, "RGBA")
    for layer in range(layers):
        height = y + (layer + 0.5) * pitch
        for mesh in meshes:
            lines = trimesh.intersections.mesh_plane(mesh, [0, 1, 0], [0, height, 0])
            if not len(lines):
                continue
            for row in range(depth):
                for left, end in spans(lines, z + (row + 0.5) * pitch):
                    start = max(0, math.ceil((left - x) / pitch - 0.5))
                    stop = min(width, math.ceil((end - x) / pitch - 0.5))
                    if stop > start:
                        v = layer * depth + row
                        strip.paste(color, (start, v, stop, v + 1))
    if not strip.getbbox():
        parser.error("no covered pixels, increase --ppm")
    manifest = {
        "image": "stack.png",
        "width": width,
        "height": depth,
        "layers": layers,
        "pivot": [width / 2, depth / 2],
        "pitch_m": pitch,
        "origin_m": [float(x), float(y), float(z)],
        "order": "bottom-up (+Y), rows along +Z, columns along +X",
    }
    args.out.mkdir(parents=True, exist_ok=False)
    strip.save(args.out / "stack.png")
    (args.out / "stack.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
