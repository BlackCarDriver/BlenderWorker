#!/usr/bin/env python3
"""Pre-submit checks for an exported GLB.

    python3 tools/validate_glb.py data/farmhouse/3/model.glb
    python3 tools/validate_glb.py model.glb --require-textures --max-extent 20

Exit code 1 when a check fails. Everything here is deterministic, so it belongs
in the loop before rendering and before `pi-submit submit` — it catches the two
mistakes that waste the most time: a GLB exported without embedded textures, and
a GLB whose bounding box is dominated by the ground plane (model-viewer then
frames the lawn and shrinks the building to a dot).

glTF is Y-up, so "standing on the ground" means bounding-box min Y ≈ 0.
"""
from __future__ import annotations

import argparse
import json
import struct
import sys

# ── GLB container ──────────────────────────────────────────────────────────


def read_glb(path):
    with open(path, "rb") as fh:
        data = fh.read()
    if data[:4] != b"glTF":
        raise SystemExit("not a GLB: missing glTF magic")
    version, length = struct.unpack_from("<II", data, 4)
    if version != 2:
        raise SystemExit(f"unsupported GLB version {version}")
    if length != len(data):
        raise SystemExit(f"declared length {length} != file size {len(data)}")

    offset, chunks = 12, {}
    while offset < length:
        clen, ctype = struct.unpack_from("<I4s", data, offset)
        body = data[offset + 8: offset + 8 + clen]
        chunks[ctype.decode("ascii", "replace").strip("\x00")] = body
        offset += 8 + clen + (-clen % 4)
    if "JSON" not in chunks:
        raise SystemExit("GLB has no JSON chunk")
    return json.loads(chunks["JSON"])


# ── scene bounds ───────────────────────────────────────────────────────────


def mat4(node):
    if "matrix" in node:
        m = node["matrix"]                      # column-major
        return [[m[c * 4 + r] for c in range(4)] for r in range(4)]
    tx, ty, tz = node.get("translation", (0, 0, 0))
    qx, qy, qz, qw = node.get("rotation", (0, 0, 0, 1))
    sx, sy, sz = node.get("scale", (1, 1, 1))
    r = [
        [1 - 2 * (qy * qy + qz * qz), 2 * (qx * qy - qz * qw), 2 * (qx * qz + qy * qw)],
        [2 * (qx * qy + qz * qw), 1 - 2 * (qx * qx + qz * qz), 2 * (qy * qz - qx * qw)],
        [2 * (qx * qz - qy * qw), 2 * (qy * qz + qx * qw), 1 - 2 * (qx * qx + qy * qy)],
    ]
    # the rotation columns are the basis vectors, so scale multiplies columns
    return [
        [r[0][0] * sx, r[0][1] * sy, r[0][2] * sz, tx],
        [r[1][0] * sx, r[1][1] * sy, r[1][2] * sz, ty],
        [r[2][0] * sx, r[2][1] * sy, r[2][2] * sz, tz],
        [0, 0, 0, 1],
    ]


def multiply(a, b):
    return [[sum(a[r][k] * b[k][c] for k in range(4)) for c in range(4)] for r in range(4)]


def apply(m, p):
    x, y, z = p
    return (
        m[0][0] * x + m[0][1] * y + m[0][2] * z + m[0][3],
        m[1][0] * x + m[1][1] * y + m[1][2] * z + m[1][3],
        m[2][0] * x + m[2][1] * y + m[2][2] * z + m[2][3],
    )


def scene_bounds(gltf):
    """Union of every mesh bounds, transformed into scene space."""
    lo = [float("inf")] * 3
    hi = [float("-inf")] * 3
    missing = 0
    stack = [(index, [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]])
             for index in gltf.get("scenes", [{}])[gltf.get("scene", 0)].get("nodes", [])]
    while stack:
        index, parent = stack.pop()
        node = gltf["nodes"][index]
        world = multiply(parent, mat4(node))
        mesh_index = node.get("mesh")
        if mesh_index is not None:
            for prim in gltf["meshes"][mesh_index].get("primitives", []):
                pos = prim.get("attributes", {}).get("POSITION")
                if pos is None or "min" not in gltf["accessors"][pos]:
                    missing += 1
                    continue
                acc = gltf["accessors"][pos]
                for corner in product(acc["min"], acc["max"]):
                    x, y, z = apply(world, corner)
                    lo[0], lo[1], lo[2] = min(lo[0], x), min(lo[1], y), min(lo[2], z)
                    hi[0], hi[1], hi[2] = max(hi[0], x), max(hi[1], y), max(hi[2], z)
        for child in node.get("children", []):
            stack.append((child, world))
    if missing and lo[0] == float("inf"):
        return None, missing
    return (lo, hi), missing


def product(a, b):
    for x in (a[0], b[0]):
        for y in (a[1], b[1]):
            for z in (a[2], b[2]):
                yield (x, y, z)


# ── checks ─────────────────────────────────────────────────────────────────


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("glb")
    ap.add_argument("--require-textures", dest="textures", action="store_true",
                    help="fail when the GLB has materials but no embedded images")
    ap.add_argument("--max-extent", type=float, default=20.0,
                    help="largest allowed bounding-box edge in metres (default 20)")
    ap.add_argument("--min-extent", type=float, default=0.02,
                    help="smallest allowed bounding-box edge in metres (default 0.02); "
                         "catches empty or collapsed exports without rejecting real props "
                         "such as a 0.1 m mug")
    ap.add_argument("--require-grounded", dest="grounded", action="store_true",
                    help="fail when the model floats above or sinks below y=0")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args()

    gltf = read_glb(args.glb)
    problems, notes = [], []

    if not gltf.get("meshes"):
        problems.append("GLB contains no meshes")
    external = [x.get("uri") for x in gltf.get("buffers", []) + gltf.get("images", []) if x.get("uri")]
    if external:
        problems.append(f"{len(external)} external resource(s); the viewer is offline: {external[:3]}")

    materials = gltf.get("materials", [])
    images = gltf.get("images", [])
    if args.textures and materials and not images:
        problems.append(f"{len(materials)} materials but 0 embedded textures (bake did not run or was not saved)")

    bounds, missing = scene_bounds(gltf)
    if bounds is None:
        problems.append("no POSITION bounds available")
        size = None
    else:
        lo, hi = bounds
        size = tuple(round(hi[i] - lo[i], 2) for i in range(3))
        widest = max(size)
        if args.max_extent and widest > args.max_extent:
            problems.append(f"bounding box {size} exceeds {args.max_extent} m — check the ground plane, "
                            "model-viewer will frame the lawn instead of the model")
        if args.min_extent and widest < args.min_extent:
            problems.append(f"bounding box {size} looks degenerate")
        notes.append(f"bbox {size} m (x,z ground · y up), y min {lo[1]:.3f}")
        if lo[1] > 0.05:
            notes.append(f"model floats {lo[1]:.2f} m above y=0")
            if args.grounded:
                problems.append(f"model floats {lo[1]:.2f} m above y=0")
        if lo[1] < -0.35:
            notes.append(f"model sinks {-lo[1]:.2f} m below y=0")

    if not args.quiet:
        print(f"{args.glb}: meshes={len(gltf.get('meshes', []))} "
              f"materials={len(materials)} images={len(images)}")
        for note in notes:
            print(f"  · {note}")
        for problem in problems:
            print(f"  ✗ {problem}")
        if not problems:
            print("  ✓ pass")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
