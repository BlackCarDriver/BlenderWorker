#!/usr/bin/env python3
"""Generate a stylized low-poly Roman soldier as a self-contained glTF binary.

This intentionally uses only Python's standard library, so Blender is not required.
The result is suitable for previewing in Three.js/model-viewer.
"""
from __future__ import annotations

import argparse
import json
import math
import struct
from pathlib import Path

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("output", type=Path, help="Path for the exported GLB")
parser.add_argument("--blue-plume", action="store_true", help="Alternate palette for version comparison")
args = parser.parse_args()
OUT = args.output

# Warm toy-like palette.
MATERIALS = [
    ("skin", (0.78, 0.40, 0.20, 1), 0.0, 0.85),
    ("skin-light", (0.98, 0.64, 0.36, 1), 0.0, 0.82),
    ("red", (0.62, 0.035, 0.045, 1), 0.0, 0.75),
    ("red-light", (0.90, 0.07, 0.055, 1), 0.0, 0.70),
    ("gold", (0.92, 0.48, 0.055, 1), 0.78, 0.28),
    ("gold-light", (1.0, 0.72, 0.16, 1), 0.72, 0.24),
    ("leather", (0.20, 0.055, 0.025, 1), 0.0, 0.9),
    ("iron", (0.08, 0.10, 0.13, 1), 0.78, 0.28),
    ("silver", (0.72, 0.78, 0.84, 1), 0.9, 0.18),
    ("black", (0.008, 0.006, 0.005, 1), 0.0, 0.8),
    ("plume", (0.05, 0.26, 0.87, 1) if args.blue_plume else (0.90, 0.07, 0.055, 1), 0.0, 0.70),
]
MAT = {name: i for i, (name, *_rest) in enumerate(MATERIALS)}

meshes: list[dict] = []


def vadd(a, b):
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def vsub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def cross(a, b):
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def norm(a):
    length = math.sqrt(a[0] ** 2 + a[1] ** 2 + a[2] ** 2) or 1.0
    return (a[0] / length, a[1] / length, a[2] / length)


def add_mesh(name: str, triangles: list[tuple[tuple[float, float, float], ...]], material: str):
    positions: list[float] = []
    normals: list[float] = []
    indices: list[int] = []
    for triangle in triangles:
        normal = norm(cross(vsub(triangle[1], triangle[0]), vsub(triangle[2], triangle[0])))
        start = len(positions) // 3
        for point in triangle:
            positions.extend(point)
            normals.extend(normal)
        indices.extend((start, start + 1, start + 2))
    meshes.append({"name": name, "positions": positions, "normals": normals, "indices": indices, "material": MAT[material]})


def box(name, center, size, material, bevel=False):
    cx, cy, cz = center
    sx, sy, sz = (value / 2 for value in size)
    x0, x1, y0, y1, z0, z1 = cx - sx, cx + sx, cy - sy, cy + sy, cz - sz, cz + sz
    faces = [
        ((x0, y0, z0), (x1, y0, z0), (x1, y0, z1), (x0, y0, z1)),
        ((x1, y1, z0), (x0, y1, z0), (x0, y1, z1), (x1, y1, z1)),
        ((x0, y1, z0), (x0, y0, z0), (x0, y0, z1), (x0, y1, z1)),
        ((x1, y0, z0), (x1, y1, z0), (x1, y1, z1), (x1, y0, z1)),
        ((x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)),
        ((x0, y1, z0), (x1, y1, z0), (x1, y0, z0), (x0, y0, z0)),
    ]
    triangles = []
    for a, b, c, d in faces:
        triangles.extend(((a, b, c), (a, c, d)))
    add_mesh(name, triangles, material)


def sphere(name, center, scale, material, segments=12, rings=6, theta_max=math.pi):
    """Faceted UV sphere. theta_max=pi/2 creates a dome above the equator."""
    cx, cy, cz = center
    sx, sy, sz = scale
    triangles = []
    for ring in range(rings):
        t0 = theta_max * ring / rings
        t1 = theta_max * (ring + 1) / rings
        for segment in range(segments):
            p0 = 2 * math.pi * segment / segments
            p1 = 2 * math.pi * (segment + 1) / segments

            def point(t, p):
                return (
                    cx + sx * math.sin(t) * math.cos(p),
                    cy + sy * math.sin(t) * math.sin(p),
                    cz + sz * math.cos(t),
                )

            a, b, c, d = point(t0, p0), point(t0, p1), point(t1, p1), point(t1, p0)
            triangles.append((a, b, c))
            triangles.append((a, c, d))
    # Close the equator for a dome; the hidden bottom of the head does not need a cap.
    if theta_max < math.pi:
        z = cz
        for segment in range(segments):
            p0 = 2 * math.pi * segment / segments
            p1 = 2 * math.pi * (segment + 1) / segments
            a = (cx, cy, z)
            b = (cx + sx * math.cos(p1), cy + sy * math.sin(p1), z)
            c = (cx + sx * math.cos(p0), cy + sy * math.sin(p0), z)
            triangles.append((a, b, c))
    add_mesh(name, triangles, material)


def cylinder(name, center, radius, depth, material, segments=12, axis="z", top_radius=None):
    """Faceted cylinder or cone. axis can be z or y."""
    cx, cy, cz = center
    r0 = radius
    r1 = radius if top_radius is None else top_radius
    triangles = []

    def point(rad, angle, along):
        if axis == "z":
            return (cx + rad * math.cos(angle), cy + rad * math.sin(angle), cz + along)
        return (cx + rad * math.cos(angle), cy + along, cz + rad * math.sin(angle))

    half = depth / 2
    for i in range(segments):
        a0 = 2 * math.pi * i / segments
        a1 = 2 * math.pi * (i + 1) / segments
        p00, p01 = point(r0, a0, -half), point(r0, a1, -half)
        p10, p11 = point(r1, a0, half), point(r1, a1, half)
        triangles.extend(((p00, p01, p11), (p00, p11, p10)))
        bottom = point(0, 0, -half)
        top = point(0, 0, half)
        triangles.extend(((bottom, p01, p00), (top, p10, p11)))
    add_mesh(name, triangles, material)


def extruded_polygon(name, center, points_xz, depth, material):
    """Extrude a polygon in the x/z plane along y."""
    cx, cy, cz = center
    front_y, back_y = cy - depth / 2, cy + depth / 2
    front = [(cx + x, front_y, cz + z) for x, z in points_xz]
    back = [(cx + x, back_y, cz + z) for x, z in points_xz]
    triangles = []
    for i in range(1, len(points_xz) - 1):
        triangles.append((front[0], front[i + 1], front[i]))
        triangles.append((back[0], back[i], back[i + 1]))
    for i in range(len(points_xz)):
        j = (i + 1) % len(points_xz)
        triangles.extend(((front[i], front[j], back[j]), (front[i], back[j], back[i])))
    add_mesh(name, triangles, material)


# --- Cape and body -------------------------------------------------------
extruded_polygon("cape", (0, 0.38, 1.58), [(-0.45, 0.64), (0.45, 0.64), (0.70, -0.62), (-0.70, -0.62)], 0.08, "red")
box("tunic", (0, 0, 1.42), (0.78, 0.54, 0.92), "red")
box("tunic-front", (0, -0.30, 1.48), (0.58, 0.05, 0.65), "red-light")
box("belt", (0, -0.01, 1.84), (0.88, 0.63, 0.13), "leather")
box("belt-buckle", (0, -0.35, 1.84), (0.18, 0.06, 0.18), "gold-light")

# Legs, boots, and the segmented toy-like skirt.
box("left-boot", (-0.24, -0.01, 0.20), (0.34, 0.48, 0.38), "leather")
box("right-boot", (0.24, -0.01, 0.20), (0.34, 0.48, 0.38), "leather")
box("left-leg", (-0.23, 0, 0.58), (0.25, 0.30, 0.42), "skin")
box("right-leg", (0.23, 0, 0.58), (0.25, 0.30, 0.42), "skin")
for i, x in enumerate((-0.34, -0.17, 0, 0.17, 0.34)):
    box(f"skirt-plate-{i}", (x, -0.31, 1.15), (0.13, 0.08, 0.47), "gold")

# Chest armor, shoulder guards, arms.
box("breastplate", (0, -0.32, 1.69), (0.78, 0.16, 0.68), "gold")
box("breastplate-inset", (0, -0.415, 1.69), (0.47, 0.035, 0.40), "red")
box("chest-stripe", (0, -0.445, 1.69), (0.08, 0.025, 0.40), "gold-light")
sphere("left-pauldron", (-0.47, 0, 1.98), (0.27, 0.25, 0.20), "gold-light")
sphere("right-pauldron", (0.47, 0, 1.98), (0.27, 0.25, 0.20), "gold-light")
cylinder("left-arm", (-0.57, 0, 1.68), 0.14, 0.58, "skin", segments=8)
cylinder("right-arm", (0.57, 0, 1.68), 0.14, 0.58, "skin", segments=8)
box("left-cuff", (-0.57, 0, 1.43), (0.28, 0.30, 0.13), "gold")
box("right-cuff", (0.57, 0, 1.43), (0.28, 0.30, 0.13), "gold")
sphere("left-hand", (-0.57, -0.01, 1.29), (0.16, 0.15, 0.16), "skin-light")
sphere("right-hand", (0.57, -0.01, 1.29), (0.16, 0.15, 0.16), "skin-light")

# Head and expressive face.
sphere("head", (0, -0.01, 2.48), (0.36, 0.32, 0.43), "skin-light", segments=12, rings=6)
sphere("left-ear", (-0.34, -0.01, 2.50), (0.08, 0.07, 0.11), "skin")
sphere("right-ear", (0.34, -0.01, 2.50), (0.08, 0.07, 0.11), "skin")
sphere("nose", (0, -0.34, 2.47), (0.09, 0.08, 0.12), "skin")
sphere("left-eye", (-0.13, -0.295, 2.60), (0.045, 0.025, 0.055), "black", segments=8, rings=4)
sphere("right-eye", (0.13, -0.295, 2.60), (0.045, 0.025, 0.055), "black", segments=8, rings=4)
box("mouth", (0, -0.315, 2.34), (0.16, 0.025, 0.035), "leather")

# Helmet, crest, and cheek guards.
sphere("helmet-dome", (0, -0.01, 2.72), (0.43, 0.38, 0.34), "gold", segments=12, rings=5, theta_max=math.pi / 2)
box("helmet-brim", (0, -0.02, 2.58), (0.88, 0.67, 0.11), "gold-light")
box("helmet-front-band", (0, -0.37, 2.67), (0.68, 0.08, 0.12), "gold-light")
box("left-cheek-guard", (-0.32, -0.31, 2.45), (0.14, 0.10, 0.28), "gold")
box("right-cheek-guard", (0.32, -0.31, 2.45), (0.14, 0.10, 0.28), "gold")
box("helmet-crest", (0, 0.02, 3.06), (0.12, 0.52, 0.38), "plume")
# Crest top feathers as three chunky red fins.
for i, y in enumerate((-0.18, 0, 0.18)):
    sphere(f"crest-feather-{i}", (0, y, 3.22), (0.10, 0.13, 0.18), "plume", segments=8, rings=4)

# Shield: gold outer body, red inset, boss, and cross emblem.
shield = [(-0.33, -0.57), (0.33, -0.57), (0.44, -0.42), (0.44, 0.34), (0.26, 0.57), (-0.26, 0.57), (-0.44, 0.34), (-0.44, -0.42)]
extruded_polygon("shield-gold-body", (-1.02, -0.42, 1.53), shield, 0.15, "gold-light")
shield_inner = [(-0.27, -0.48), (0.27, -0.48), (0.34, -0.35), (0.34, 0.28), (0.20, 0.46), (-0.20, 0.46), (-0.34, 0.28), (-0.34, -0.35)]
extruded_polygon("shield-red-face", (-1.02, -0.515, 1.53), shield_inner, 0.035, "red")
# A simple raised gold cross and central boss.
box("shield-cross-v", (-1.02, -0.56, 1.53), (0.09, 0.045, 0.72), "gold-light")
box("shield-cross-h", (-1.02, -0.565, 1.53), (0.48, 0.045, 0.09), "gold-light")
sphere("shield-boss", (-1.02, -0.61, 1.53), (0.14, 0.08, 0.14), "gold")

# Sword: chunky gladius on the right.
blade = [(-0.105, -0.05), (0.105, -0.05), (0.14, 0.52), (0.0, 0.76), (-0.14, 0.52)]
extruded_polygon("sword-blade", (0.86, -0.15, 1.13), blade, 0.07, "silver")
box("sword-center-ridge", (0.86, -0.195, 1.47), (0.035, 0.025, 0.56), "gold-light")
box("sword-guard", (0.86, -0.15, 1.04), (0.48, 0.12, 0.10), "gold")
box("sword-grip", (0.86, -0.15, 0.86), (0.12, 0.14, 0.30), "leather")
sphere("sword-pommel", (0.86, -0.15, 0.67), (0.11, 0.11, 0.11), "gold")


def pack_f32(values):
    return struct.pack("<" + "f" * len(values), *values)


def pack_u16(values):
    return struct.pack("<" + "H" * len(values), *values)


# Build one binary buffer and accessors for each primitive.
binary = bytearray()
buffer_views = []
accessors = []

def align4():
    while len(binary) % 4:
        binary.append(0)


def add_attribute(values, component_type, count, type_name, target, min_values=None, max_values=None):
    align4()
    offset = len(binary)
    raw = pack_f32(values) if component_type == 5126 else pack_u16(values)
    binary.extend(raw)
    view_index = len(buffer_views)
    buffer_views.append({"buffer": 0, "byteOffset": offset, "byteLength": len(raw), "target": target})
    accessor = {
        "bufferView": view_index,
        "componentType": component_type,
        "count": count,
        "type": type_name,
    }
    if min_values is not None:
        accessor["min"] = min_values
        accessor["max"] = max_values
    accessors.append(accessor)
    return len(accessors) - 1


gltf_meshes = []
nodes = []
for mesh in meshes:
    # The modeling helpers use Z-up because it is convenient to author. Convert
    # to glTF's Y-up convention while preserving a right-handed coordinate system;
    # the soldier's face (negative authoring-Y) then faces positive glTF-Z.
    raw_positions = mesh["positions"]
    raw_normals = mesh["normals"]
    positions = []
    normals = []
    for i in range(0, len(raw_positions), 3):
        x, y, z = raw_positions[i:i + 3]
        positions.extend((x, z, -y))
    for i in range(0, len(raw_normals), 3):
        x, y, z = raw_normals[i:i + 3]
        normals.extend((x, z, -y))
    indices = mesh["indices"]
    vertex_count = len(positions) // 3
    p_min = [min(positions[i::3]) for i in range(3)]
    p_max = [max(positions[i::3]) for i in range(3)]
    position_accessor = add_attribute(positions, 5126, vertex_count, "VEC3", 34962, p_min, p_max)
    normal_accessor = add_attribute(normals, 5126, vertex_count, "VEC3", 34962)
    index_accessor = add_attribute(indices, 5123, len(indices), "SCALAR", 34963)
    gltf_meshes.append({
        "name": mesh["name"],
        "primitives": [{
            "attributes": {"POSITION": position_accessor, "NORMAL": normal_accessor},
            "indices": index_accessor,
            "material": mesh["material"],
            "mode": 4,
        }],
    })
    nodes.append({"name": mesh["name"], "mesh": len(gltf_meshes) - 1})

materials = []
for name, color, metallic, roughness in MATERIALS:
    materials.append({
        "name": name,
        "pbrMetallicRoughness": {
            "baseColorFactor": list(color),
            "metallicFactor": metallic,
            "roughnessFactor": roughness,
        },
        "doubleSided": True,
    })

gltf = {
    "asset": {"version": "2.0", "generator": "standard-library roman soldier generator"},
    "scene": 0,
    "scenes": [{"name": "Roman Soldier", "nodes": list(range(len(nodes)))}],
    "nodes": nodes,
    "meshes": gltf_meshes,
    "materials": materials,
    "accessors": accessors,
    "bufferViews": buffer_views,
    "buffers": [{"byteLength": len(binary)}],
}

json_bytes = json.dumps(gltf, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
while len(json_bytes) % 4:
    json_bytes += b" "
while len(binary) % 4:
    binary.append(0)

glb = bytearray()
glb.extend(struct.pack("<I", 0x46546C67))  # magic: glTF

glb.extend(struct.pack("<I", 2))
total_length = 12 + 8 + len(json_bytes) + 8 + len(binary)
glb.extend(struct.pack("<I", total_length))
glb.extend(struct.pack("<I", len(json_bytes)))
glb.extend(struct.pack("<I", 0x4E4F534A))  # JSON

glb.extend(json_bytes)
glb.extend(struct.pack("<I", len(binary)))
glb.extend(struct.pack("<I", 0x004E4942))  # BIN\0

glb.extend(binary)

with OUT.open("xb") as out:
    out.write(glb)
print(f"Wrote {OUT} ({len(glb):,} bytes, {len(meshes)} parts)")
