"""Realistic low-poly farmhouse — Blender 5 headless build.

    blender -b --python build_realistic.py -- --out-dir /tmp/farmhouse-real [--quick]

Outputs in --out-dir:
    model.glb               self-contained GLB (geometry detail + flat materials)
    farmhouse.blend         editable source
    front.png side.png three-quarter.png back.png

Realism comes from geometry and material variation rather than textures: procedural
node textures do not survive a GLB export, so shingle rows, stone courses, plank
boards and per-piece colour tints keep the look identical in Blender and in
model-viewer.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import random
import sys
import time

argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
HERE = os.path.dirname(os.path.abspath(__file__))
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--out-dir", default=HERE)
parser.add_argument("--seed", type=int, default=7, help="weathering variation seed")
parser.add_argument("--stage", choices=("all", "bake", "render", "export"), default="all",
                    help="bake: warm the texture cache; render/export: run one step only")
parser.add_argument("--views", default="three-quarter,front,side,back",
                    help="comma-separated subset of the four cameras")
parser.add_argument("--res", type=int, default=0, help="square render size in px (1000, or 560 with --quick)")
parser.add_argument("--samples", type=int, default=0, help="Cycles samples (96, or 16 with --quick)")
parser.add_argument("--bake-cache", default=os.path.join(HERE, ".cache", "bake"),
                    help="where baked material textures are reused from")
parser.add_argument("--force-bake", action="store_true", help="ignore the texture cache")
parser.add_argument("--quick", action="store_true", help="small, fast preview renders")
parser.add_argument("--no-bake", action="store_true", help="skip baking (debug the raw materials)")
args = parser.parse_args(argv)

VIEW_NAMES = ("three-quarter", "front", "side", "back")
args.view_list = [v.strip() for v in args.views.split(",") if v.strip()]
_unknown = [v for v in args.view_list if v not in VIEW_NAMES]
if _unknown:
    parser.error(f"unknown view(s): {', '.join(_unknown)}; choose from {', '.join(VIEW_NAMES)}")
if args.res <= 0:
    args.res = 560 if args.quick else 1000
if args.samples <= 0:
    args.samples = 16 if args.quick else 96
OUT = os.path.abspath(args.out_dir)
os.makedirs(OUT, exist_ok=True)
rng = random.Random(args.seed)

import bpy  # noqa: E402
import mathutils  # noqa: E402

# ── scene ───────────────────────────────────────────────────────────────────

bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
scene.unit_settings.system = "METRIC"


# ── materials ───────────────────────────────────────────────────────────────

def new_mat(name, color, roughness=0.9, metallic=0.0, spec=0.5):
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    bsdf = next((n for n in nodes if n.type == "BSDF_PRINCIPLED"), None)
    if bsdf is None:
        nodes.clear()
        bsdf = nodes.new("ShaderNodeBsdfPrincipled")
        out = nodes.new("ShaderNodeOutputMaterial")
        links.new(bsdf.outputs[0], out.inputs[0])
    bsdf.inputs["Base Color"].default_value = (*color, 1.0)
    bsdf.inputs["Roughness"].default_value = roughness
    bsdf.inputs["Metallic"].default_value = metallic
    if "Specular IOR Level" in bsdf.inputs:
        bsdf.inputs["Specular IOR Level"].default_value = spec
    return mat


def tint(base, amount):
    return tuple(max(0.0, min(1.0, c * (1.0 + amount))) for c in base)


PLASTER = (0.80, 0.77, 0.70)
TILE = (0.36, 0.20, 0.15)
STONE = (0.52, 0.50, 0.45)
WOOD = (0.38, 0.31, 0.24)

MAT = {
    "wall":   new_mat("Plaster", PLASTER, 0.92),
    "trim":   new_mat("TrimWood", (0.36, 0.24, 0.14), 0.78),
    "glass":  new_mat("Glass", (0.36, 0.45, 0.52), 0.08, metallic=0.15, spec=0.9),
    "metal":  new_mat("Iron", (0.13, 0.13, 0.14), 0.45, metallic=0.85),
    "grass":  new_mat("Grass", (0.29, 0.36, 0.23), 1.00),
    "dirt":   new_mat("Dirt", (0.46, 0.40, 0.32), 1.00),
    "smoke":  new_mat("Smoke", (0.86, 0.86, 0.88), 1.00),
}
# weathered variants: real buildings are never one flat colour
SHINGLE = [new_mat(f"Tile{i}", tint(TILE, t), 0.62 + 0.05 * i, spec=0.35)
           for i, t in enumerate((-0.22, -0.12, 0.0, 0.12, 0.24))]
STONES = [new_mat(f"Stone{i}", tint(STONE, t), 0.95)
          for i, t in enumerate((-0.22, -0.12, 0.0, 0.10, 0.20))]
PLANKS = [new_mat(f"Wood{i}", tint(WOOD, t), 0.80 + 0.04 * i)
          for i, t in enumerate((-0.12, -0.06, 0.0, 0.05, 0.10))]
LEAVES = [new_mat(f"Leaf{i}", c, 0.88)
          for i, c in enumerate(((0.17, 0.29, 0.12), (0.21, 0.35, 0.14),
                                 (0.13, 0.24, 0.10), (0.24, 0.38, 0.16)))]

pick = lambda seq: seq[rng.randrange(len(seq))]  # noqa: E731


def add_texture(mat, kind):
    """Wire a small procedural pattern into the base colour.

    The pattern has no UV mapping of its own; the bake pass rasterises it into a
    texture atlas so the exported GLB carries the same surface detail.
    """
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    bsdf = next(n for n in nodes if n.type == "BSDF_PRINCIPLED")
    base = tuple(bsdf.inputs["Base Color"].default_value)

    if kind == "plaster":
        tex = nodes.new("ShaderNodeTexNoise")
        tex.inputs["Scale"].default_value = 26.0
        tex.inputs["Detail"].default_value = 5.0
        tex.inputs["Roughness"].default_value = 0.65
        ramp = nodes.new("ShaderNodeValToRGB")
        ramp.color_ramp.elements[0].color = (*tint(base[:3], -0.055), 1.0)
        ramp.color_ramp.elements[1].color = (*tint(base[:3], 0.03), 1.0)
    elif kind == "wood":
        tex = nodes.new("ShaderNodeTexWave")
        tex.wave_type = "BANDS"
        tex.bands_direction = "Y"
        tex.inputs["Scale"].default_value = 22.0
        tex.inputs["Distortion"].default_value = 7.0
        tex.inputs["Detail"].default_value = 3.0
        ramp = nodes.new("ShaderNodeValToRGB")
        ramp.color_ramp.elements[0].color = (*tint(base[:3], -0.16), 1.0)
        ramp.color_ramp.elements[1].color = (*tint(base[:3], 0.10), 1.0)
    elif kind == "tile":
        tex = nodes.new("ShaderNodeTexNoise")
        tex.inputs["Scale"].default_value = 15.0
        tex.inputs["Detail"].default_value = 4.0
        tex.inputs["Roughness"].default_value = 0.6
        ramp = nodes.new("ShaderNodeValToRGB")
        ramp.color_ramp.elements[0].color = (*tint(base[:3], -0.13), 1.0)
        ramp.color_ramp.elements[1].color = (*tint(base[:3], 0.10), 1.0)
    elif kind == "stone":
        tex = nodes.new("ShaderNodeTexNoise")
        tex.inputs["Scale"].default_value = 9.0
        tex.inputs["Detail"].default_value = 7.0
        tex.inputs["Roughness"].default_value = 0.7
        ramp = nodes.new("ShaderNodeValToRGB")
        ramp.color_ramp.elements[0].color = (*tint(base[:3], -0.14), 1.0)
        ramp.color_ramp.elements[1].color = (*tint(base[:3], 0.14), 1.0)
    elif kind == "leaf":
        tex = nodes.new("ShaderNodeTexNoise")
        tex.inputs["Scale"].default_value = 3.0
        tex.inputs["Detail"].default_value = 4.0
        ramp = nodes.new("ShaderNodeValToRGB")
        ramp.color_ramp.elements[0].color = (*tint(base[:3], -0.10), 1.0)
        ramp.color_ramp.elements[1].color = (*tint(base[:3], 0.10), 1.0)
    else:
        return mat

    links.new(tex.outputs["Fac"], ramp.inputs["Fac"])
    links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])
    # a gentle bump makes the Cycles render read as a real surface
    bump = nodes.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = 0.12 if kind in ("wood", "tile") else 0.18
    bump.inputs["Distance"].default_value = 0.02
    links.new(tex.outputs["Fac"], bump.inputs["Height"])
    links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    return mat


for _m in SHINGLE:
    add_texture(_m, "tile")
for _m in STONES + [MAT.get("dirt")]:
    if _m is not None:
        add_texture(_m, "stone")
for _m in PLANKS:
    add_texture(_m, "wood")
for _m in LEAVES:
    add_texture(_m, "leaf")
for _k in ("wall", "trim", "glass"):
    add_texture(MAT[_k], "plaster" if _k != "glass" else "stone")
add_texture(MAT["grass"], "stone")


# ── primitives ──────────────────────────────────────────────────────────────

def _finish(obj, name, mat, bevel=0.0, smooth=False):
    obj.name = name
    obj.data.name = name
    obj.data.materials.clear()
    obj.data.materials.append(mat)
    if bevel > 0.0:
        bpy.context.view_layer.objects.active = obj
        mod = obj.modifiers.new("Bevel", "BEVEL")
        mod.width = bevel
        mod.segments = 2
        mod.limit_method = "ANGLE"
        bpy.ops.object.modifier_apply(modifier=mod.name)
    if smooth:
        bpy.ops.object.shade_smooth()
    else:
        bpy.ops.object.shade_flat()
    return obj


def box(name, loc, size, mat, rot=(0, 0, 0), bevel=0.0):
    bpy.ops.mesh.primitive_cube_add(size=1, location=loc, rotation=rot)
    obj = bpy.context.object
    obj.scale = size
    bpy.ops.object.transform_apply(location=False, rotation=True, scale=True)
    return _finish(obj, name, mat, bevel)


def cyl(name, loc, size, mat, verts=16, rot=(0, 0, 0), smooth=True):
    bpy.ops.mesh.primitive_cylinder_add(vertices=verts, radius=0.5, depth=1.0,
                                        location=loc, rotation=rot)
    obj = bpy.context.object
    obj.scale = size
    bpy.ops.object.transform_apply(location=False, rotation=True, scale=True)
    return _finish(obj, name, mat, smooth=smooth)


def cone(name, loc, size, mat, verts=8, rot=(0, 0, 0)):
    bpy.ops.mesh.primitive_cone_add(vertices=verts, radius1=0.5, radius2=0.0,
                                    depth=1.0, location=loc, rotation=rot)
    obj = bpy.context.object
    obj.scale = size
    bpy.ops.object.transform_apply(location=False, rotation=True, scale=True)
    return _finish(obj, name, mat, smooth=False)


def blob(name, loc, size, mat, subdiv=2, rot=(0, 0, 0)):
    bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=subdiv, radius=0.5, location=loc)
    obj = bpy.context.object
    obj.scale = size
    obj.rotation_euler = rot
    bpy.ops.object.transform_apply(location=False, rotation=True, scale=True)
    return _finish(obj, name, mat, smooth=True)


def poly(name, verts, faces, mat, bevel=0.0):
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(verts, [], faces)
    mesh.validate()
    mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.collection.objects.link(obj)
    return _finish(obj, name, mat, bevel=bevel)


def slab(name, quad, thickness, mat):
    obj = poly(name, quad, [(0, 1, 2, 3)], mat)
    mod = obj.modifiers.new("Solidify", "SOLIDIFY")
    mod.thickness = thickness
    mod.offset = 0.0
    bpy.context.view_layer.objects.active = obj
    bpy.ops.object.modifier_apply(modifier=mod.name)
    return obj


# ── dimensions (metres) ─────────────────────────────────────────────────────

W, D = 4.6, 3.4           # wall footprint
H = 2.30                  # wall height
RIDGE = 1.55              # roof rise
OVER = 0.32               # eave overhang
half_w, half_d = W / 2, D / 2
PITCH = math.atan2(RIDGE, half_w + OVER)
eave_z = H - 0.05
ridge_z = H + RIDGE
y_f, y_b = -(half_d + OVER), half_d + OVER

# ── ground ──────────────────────────────────────────────────────────────────

box("Ground", (0, 0, -0.14), (60.0, 60.0, 0.26), MAT["grass"])
LAWN = [new_mat(f"Lawn{i}", c, 1.0) for i, c in enumerate(
    ((0.25, 0.33, 0.19), (0.32, 0.40, 0.25), (0.21, 0.28, 0.16)))]
for i in range(22):
    blob(f"LawnPatch{i}",
         (rng.uniform(-14, 14), rng.uniform(-14, 14), -0.05),
         (rng.uniform(1.2, 3.4), rng.uniform(1.2, 3.4), 0.08),
         pick(LAWN), subdiv=2)
# worn dirt apron around the house and along the path
blob("DirtApron", (0, -0.35, -0.10), (8.0, 6.6, 0.16), MAT["dirt"], subdiv=3)
box("DirtPath", (0, -3.05, -0.06), (1.05, 4.10, 0.10), MAT["dirt"])
for i in range(6):                      # ragged verge along the path
    blob(f"VergeL{i}", (-0.62 - rng.uniform(0, 0.16), -1.6 - i * 0.62, -0.05),
         (0.55, 0.85, 0.10), MAT["dirt"], subdiv=2)
    blob(f"VergeR{i}", (0.62 + rng.uniform(0, 0.16), -1.9 - i * 0.62, -0.05),
         (0.55, 0.85, 0.10), MAT["dirt"], subdiv=2)
PAVE = [new_mat(f"Pave{i}", c, 0.95) for i, c in enumerate(
    ((0.40, 0.38, 0.34), (0.46, 0.43, 0.38), (0.35, 0.33, 0.30)))]
for i in range(7):                        # irregular stepping stones, past the porch
    box(f"Step{i}",
        (rng.uniform(-0.20, 0.20), -2.98 - i * 0.44, -0.045),
        (rng.uniform(0.34, 0.48), rng.uniform(0.24, 0.32), 0.09),
        pick(PAVE), rot=(0, 0, rng.uniform(-0.18, 0.18)), bevel=0.02)

# ── walls, foundation, timber frame ─────────────────────────────────────────

box("HouseWalls", (0, 0, H / 2), (W, D, H), MAT["wall"])

# stone foundation: two courses of uneven blocks around all four faces
course_h = 0.17
for course in range(2):
    z = 0.02 + course * course_h + course_h / 2
    for side, sx in (("F", -1), ("B", 1)):
        x = -half_w - 0.10
        while x < half_w + 0.10:
            w = rng.uniform(0.30, 0.52)
            box(f"Stone{side}{course}{x:.2f}", (x + w / 2, sx * (half_d + 0.02), z),
                (w - 0.012, 0.20 + rng.uniform(0, 0.03), course_h - 0.012),
                pick(STONES), rot=(0, 0, rng.uniform(-0.05, 0.05)), bevel=0.018)
            x += w
    for side, sy in (("L", -1), ("R", 1)):
        y = -half_d
        while y < half_d:
            w = rng.uniform(0.30, 0.52)
            box(f"Stone{side}{course}{y:.2f}", (sy * (half_w + 0.02), y + w / 2, z),
                (0.20 + rng.uniform(0, 0.03), w - 0.012, course_h - 0.012),
                pick(STONES), rot=(0, rng.uniform(-0.05, 0.05), 0), bevel=0.018)
            y += w

# corner posts and sill beam
for sx in (-1, 1):
    for sy in (-1, 1):
        box(f"Post{'L' if sx < 0 else 'R'}{'F' if sy < 0 else 'B'}",
            (sx * (half_w - 0.05), sy * (half_d - 0.05), H / 2),
            (0.19, 0.19, H), pick(PLANKS), bevel=0.012)
for sy in (-1, 1):
    box(f"SillBeam{'F' if sy < 0 else 'B'}",
        (0, sy * (half_d + 0.015), H - 0.03), (W + 0.10, 0.10, 0.12),
        pick(PLANKS), bevel=0.01)

# ── gable walls ─────────────────────────────────────────────────────────────

for tag, sy in (("Front", -1), ("Back", 1)):
    y = sy * (half_d + 0.005)
    yi = y - sy * 0.075
    verts = [(-half_w, y, H), (half_w, y, H), (0, y, H + RIDGE),
             (-half_w, yi, H), (half_w, yi, H), (0, yi, H + RIDGE)]
    faces = [(0, 1, 2), (3, 5, 4), (0, 3, 4, 1), (1, 4, 5, 2), (2, 5, 3, 0)]
    poly(f"Gable{tag}", verts, faces, MAT["wall"])
    # apex block fills the mitre where the two rake boards meet
    box(f"GablePeak{tag}", (0, y + sy * 0.07, H + RIDGE - 0.07),
        (0.17, 0.10, 0.22), MAT["trim"], bevel=0.008)
    # gable barge boards follow the rake
    for sign in (-1, 1):
        length = math.hypot(half_w, RIDGE) + 0.10
        box(f"Rake{tag}{'L' if sign < 0 else 'R'}",
            (sign * half_w / 2, y + sy * 0.06, (H + ridge_z) / 2 + 0.01),
            (length, 0.11, 0.17), MAT["trim"], rot=(0, sign * PITCH, 0), bevel=0.01)

# ── roof: shingle rows on two slopes ───────────────────────────────────────

slope_len = math.hypot(half_w + OVER, RIDGE)
n_rows = 11
row_h = slope_len / n_rows
ridge_pt = mathutils.Vector((0, ridge_z))

for sign, side in ((-1, "L"), (1, "R")):
    eave_pt = mathutils.Vector((sign * (half_w + OVER), eave_z))
    # under-deck so gaps between shingles never show sky
    ix = -sign * 0.08
    slab(f"Deck{side}",
         [(sign * (half_w + OVER), y_f, eave_z), (ix, y_f, ridge_z),
          (ix, y_b, ridge_z), (sign * (half_w + OVER), y_b, eave_z)],
         0.10, MAT["trim"])
    for row in range(n_rows):
        t = (row + 0.5) / n_rows
        centre = ridge_pt.lerp(eave_pt, t)
        y = y_f + 0.03 + rng.uniform(0, 0.03)
        offset = (row % 2) * 0.17
        while y < y_b - 0.06:
            w = min(rng.uniform(0.30, 0.40), y_b - 0.03 - y)
            if w < 0.16:
                break
            box(f"Shingle{side}{row}{y:.2f}",
                (centre.x, y + w / 2, centre.y + 0.055),
                (row_h * 1.02, w - 0.018, 0.045),
                pick(SHINGLE),
                rot=(0, sign * PITCH, 0), bevel=0.008)
            y += w
        del offset

# barge boards cap the shingle ends along both rake edges
for sy in (-1, 1):
    length = math.hypot(half_w + OVER, RIDGE)
    for sign in (-1, 1):
        box(f"Barge{'F' if sy < 0 else 'B'}{'L' if sign < 0 else 'R'}",
            (sign * (half_w + OVER) / 2, sy * (half_d + OVER), (eave_z + ridge_z) / 2 - 0.02),
            (length + 0.24, 0.10, 0.20), MAT["trim"],
            rot=(0, sign * PITCH, 0), bevel=0.01)

# ridge cap tiles run past both barge planes so the roof peak is closed
for i in range(int((y_b - y_f) / 0.36) + 1):
    yy = y_f + 0.12 + i * 0.36
    box(f"RidgeTile{i}", (0, yy, ridge_z + 0.035), (0.52, 0.34, 0.16),
        pick(SHINGLE), bevel=0.02)

# a mitre block fills the notch where the two barge boards cross at the peak
for sy in (-1, 1):
    box(f"ApexCap{'F' if sy < 0 else 'B'}",
        (0, sy * (half_d + OVER), ridge_z - 0.01),
        (0.26, 0.13, 0.26), MAT["trim"], bevel=0.015)
# eave board and gutter along both sides
for sign, side in ((-1, "L"), (1, "R")):
    box(f"Fascia{side}", (sign * (half_w + OVER - 0.02), 0, eave_z - 0.11),
        (0.07, y_b - y_f, 0.16), pick(PLANKS), bevel=0.008)
    box(f"Soffit{side}", (sign * (half_w + OVER / 2), 0, eave_z - 0.05),
        (OVER, y_b - y_f, 0.05), MAT["trim"])
    cyl(f"Gutter{side}", (sign * (half_w + OVER - 0.05), 0, eave_z - 0.17),
        (0.09, 0.09, y_b - y_f - 0.1), MAT["metal"], verts=12,
        rot=(math.radians(90), 0, 0))
# downspout on the right front corner
# run the downspout from just above the ground to the gutter, never below it
_ds_top = eave_z - 0.17
_ds_bot = 0.02
cyl("Downspout", (half_w + OVER - 0.05, -half_d + 0.10, (_ds_top + _ds_bot) / 2),
    (0.06, 0.06, _ds_top - _ds_bot), MAT["metal"], verts=10)

# ── chimney ────────────────────────────────────────────────────────────────

CHX, CHY = 1.30, 0.72
CH_BASE = H + RIDGE * 0.25
box("ChimneyStack", (CHX, CHY, CH_BASE + 0.52), (0.54, 0.54, 1.90),
    new_mat("BrickBody", (0.50, 0.27, 0.21), 0.92), bevel=0.014)
# brick courses: thin bands read as mortar joints
mortar = new_mat("Mortar", (0.545, 0.50, 0.46), 0.98)
for i in range(3):
    z = CH_BASE + 0.10 + i * 0.52
    box(f"Mortar{i}", (CHX, CHY, z), (0.552, 0.552, 0.010), mortar)
box("ChimneyCap", (CHX, CHY, CH_BASE + 1.47), (0.74, 0.74, 0.12), pick(STONES), bevel=0.015)
box("ChimneyPot", (CHX, CHY, CH_BASE + 1.62), (0.30, 0.30, 0.18),
    new_mat("Pot", (0.36, 0.24, 0.19), 0.90))
for i, (dx, dy, dz, s) in enumerate([
    (0.00, 0.00, 0.16, 0.26), (0.14, 0.05, 0.44, 0.22),
    (0.02, 0.14, 0.70, 0.17), (-0.10, 0.20, 0.94, 0.13),
]):
    blob(f"Smoke{i}", (CHX + dx, CHY + dy, CH_BASE + 1.72 + dz),
         (s, s, s * 0.85), MAT["smoke"], subdiv=2,
         rot=(0, 0, rng.uniform(0, 1)))

# ── door: recessed, plank-built, iron hardware ─────────────────────────────

DOOR_W, DOOR_H = 0.92, 1.95
DY = -half_d
# the porch floor raises the doorway above grade; the door sits on that deck
PORCH_FLOOR = 0.22
DZ = PORCH_FLOOR
box("DoorRecess", (0, DY + 0.06, DZ + DOOR_H / 2), (DOOR_W, 0.20, DOOR_H), MAT["trim"])
n_planks = 6
for i in range(n_planks):
    x = -DOOR_W / 2 + DOOR_W * (i + 0.5) / n_planks
    box(f"DoorPlank{i}", (x, DY - 0.02, DZ + DOOR_H / 2),
        (DOOR_W / n_planks - 0.012, 0.06, DOOR_H), pick(PLANKS), bevel=0.006)
for z, tag in ((0.55, "Low"), (1.45, "High")):
    box(f"DoorBrace{tag}", (0, DY - 0.06, DZ + z), (DOOR_W - 0.06, 0.05, 0.14),
        pick(PLANKS), bevel=0.006)
    for sx in (-1, 1):                     # iron hinges / studs
        cyl(f"Hinge{tag}{'L' if sx < 0 else 'R'}", (sx * (DOOR_W / 2 - 0.10), DY - 0.10, DZ + z),
            (0.10, 0.10, 0.035), MAT["metal"], verts=10, rot=(math.radians(90), 0, 0))
for px in (-0.44, 0.44):                   # frame boards
    box(f"DoorJamb{'L' if px < 0 else 'R'}", (px, DY - 0.03, DZ + DOOR_H / 2),
        (0.14, 0.14, DOOR_H + 0.10), pick(PLANKS), bevel=0.01)
box("DoorLintel", (0, DY - 0.03, DZ + DOOR_H + 0.07), (1.10, 0.16, 0.16),
    pick(PLANKS), bevel=0.01)
cyl("DoorHandle", (0.30, DY - 0.12, DZ + 1.00), (0.075, 0.075, 0.05),
    MAT["metal"], verts=12, rot=(math.radians(90), 0, 0))

# ── windows: recessed frame, glazing bars, stone sill ──────────────────────


def window(name, u, v, normal, span=0.86, height=0.94, zc=1.24):
    axial = normal in ("front", "back")
    nsign = -1 if normal in ("front", "left") else 1
    t, depth = 0.11, 0.16
    inner, inner_h = span - t * 2, height - t * 2
    # glass sits just proud of the wall, trim sits a little prouder
    if axial:
        box(name + "Glass", (u, v + nsign * 0.012, zc), (inner, 0.05, inner_h), MAT["glass"])
    else:
        box(name + "Glass", (u + nsign * 0.012, v, zc), (0.05, inner, inner_h), MAT["glass"])

    def put(suffix, du, dz, su, sz, mat, dd=depth, off=0.05, bev=0.006):
        o = nsign * off
        if axial:
            box(name + suffix, (u + du, v + o, zc + dz), (su, dd, sz), mat, bevel=bev)
        else:
            box(name + suffix, (u + o, v + du, zc + dz), (dd, su, sz), mat, bevel=bev)

    put("Bot", 0, -height / 2 + t / 2, span, t, MAT["trim"])
    put("Top", 0, height / 2 - t / 2, span, t, MAT["trim"])
    put("SideL", -span / 2 + t / 2, 0, t, inner_h, MAT["trim"])
    put("SideR", span / 2 - t / 2, 0, t, inner_h, MAT["trim"])
    put("BarH", 0, 0.06, inner, 0.05, MAT["trim"], dd=0.045, off=0.07)
    put("BarV", 0, 0, 0.05, inner_h, MAT["trim"], dd=0.045, off=0.07)
    put("Sill", 0, -height / 2 - 0.06, span + 0.22, 0.10, pick(STONES),
        dd=0.20, off=0.08, bev=0.015)


window("WinFrontL", -1.52, -half_d, "front")
window("WinFrontR", 1.52, -half_d, "front")
window("WinBackL", -1.30, half_d, "back")
window("WinBackR", 1.30, half_d, "back")
window("WinLeft", -half_w, 0.20, "left", span=0.70, height=0.78)
window("WinRight", half_w, 0.20, "right", span=0.70, height=0.78)
# gable attic window
for tag, sy in (("Front", -1), ("Back", 1)):
    window(f"Attic{tag}", 0, sy * half_d, "front" if sy < 0 else "back",
           span=0.50, height=0.54, zc=H + RIDGE * 0.56)

# ── front porch: stone footing, plank deck, posts, railing, shingle canopy ─

PORCH_W = 1.96                 # width along x
PORCH_D = 0.95                 # projection out from the wall
PY0 = -half_d                  # wall face
PY1 = PY0 - PORCH_D            # outer edge of the deck
CY0 = 2.66                     # canopy height at the wall
CY1 = 2.40                     # canopy height at the outer edge
POST_Z0 = PORCH_FLOOR          # posts stand on the deck
POST_Z1 = CY1 + 0.02           # …up to the canopy

# stone footing fills the gap between grade and the raised deck
box("PorchFooting", (0, (PY0 + PY1) / 2, 0.09), (PORCH_W, PORCH_D, 0.18),
    pick(STONES), bevel=0.02)

# plank deck (boards run along x, laid out along y) over a solid sub-deck
# one solid deck: individual boards turned every seam into a hard black slot
box("PorchDeck", (0, (PY0 + PY1) / 2, PORCH_FLOOR - 0.04),
    (PORCH_W, PORCH_D, 0.08), pick(PLANKS), bevel=0.006)
# shallow board seams, cut as raised battens: they catch light instead of shadow
for i in range(1, 4):
    y = PY1 + i * PORCH_D / 4
    box(f"PorchSeam{i}", (0, y, PORCH_FLOOR + 0.002), (PORCH_W - 0.04, 0.012, 0.006),
        pick(PLANKS), bevel=0.002)

# two stone steps down to the path
box("PorchStep0", (0, PY1 - 0.19, 0.16), (1.24, 0.36, 0.10), pick(STONES), bevel=0.012)
box("PorchStep1", (0, PY1 - 0.25, 0.07), (1.32, 0.44, 0.10), pick(STONES), bevel=0.012)

# corner posts carrying the canopy beam
for sx in (-1, 1):
    tag = "L" if sx < 0 else "R"
    box(f"PorchPost{tag}", (sx * (PORCH_W / 2 - 0.10), PY1 + 0.10, (POST_Z0 + POST_Z1) / 2),
        (0.13, 0.13, POST_Z1 - POST_Z0), pick(PLANKS), bevel=0.008)
    box(f"PorchPostBase{tag}", (sx * (PORCH_W / 2 - 0.10), PY1 + 0.10, POST_Z0 + 0.05),
        (0.20, 0.20, 0.10), pick(PLANKS), bevel=0.01)
box("PorchBeam", (0, PY1 + 0.06, CY1 + 0.01), (PORCH_W - 0.10, 0.12, 0.14),
    pick(PLANKS), bevel=0.008)

# side railing: top rail, mid rail and balusters
for sx in (-1, 1):
    tag = "L" if sx < 0 else "R"
    x = sx * (PORCH_W / 2 - 0.06)
    for rz in (0.62, 1.22):
        box(f"PorchRail{tag}{int(rz * 100)}", (x, (PY0 + PY1) / 2, rz),
            (0.08, PORCH_D - 0.16, 0.08), pick(PLANKS), bevel=0.005)
    for i in range(3):
        y = PY0 - 0.22 - i * (PORCH_D - 0.44) / 2
        box(f"PorchBaluster{tag}{i}", (x, y, 0.78), (0.045, 0.045, 0.86),
            pick(PLANKS), bevel=0.004)

# canopy: sloped slab, shingle rows, fascia
CANOPY_HALF = 0.92             # canopy is narrower than the deck: clears both windows
slab("PorchCanopy",
     [(-CANOPY_HALF, PY0, CY0), (CANOPY_HALF, PY0, CY0),
      (CANOPY_HALF, PY1 + 0.16, CY1), (-CANOPY_HALF, PY1 + 0.16, CY1)],
     0.09, MAT["trim"])
for row in range(3):
    t = (row + 0.5) / 3
    y = PY0 + (PY1 + 0.16 - PY0) * t
    z = CY0 + (CY1 - CY0) * t
    for col in range(3):
        x = -0.55 + col * 0.55
        box(f"PorchTile{row}{col}", (x, y, z + 0.055), (0.50, 0.36, 0.06),
            pick(SHINGLE), bevel=0.006)
box("PorchFascia", (0, PY1 + 0.14, CY1 - 0.05), (CANOPY_HALF * 2 + 0.10, 0.08, 0.16),
    MAT["trim"], bevel=0.008)
for i, rx in enumerate((-0.70, 0.0, 0.70)):
    box(f"PorchRafter{i}", (rx, (PY0 + PY1) / 2, (CY0 + CY1) / 2 - 0.075),
        (0.08, PORCH_D + 0.02, 0.09), pick(PLANKS),
        rot=(math.atan2(CY0 - CY1, PORCH_D), 0, 0), bevel=0.005)
for sx in (-1, 1):
    box(f"PorchRake{'L' if sx < 0 else 'R'}",
        (sx * (CANOPY_HALF + 0.04), (PY0 + PY1) / 2, (CY0 + CY1) / 2),
        (0.09, PORCH_D + 0.04, 0.16), MAT["trim"],
        rot=(math.atan2(CY0 - CY1, PORCH_D), 0, 0), bevel=0.008)

# ── fence: weathered posts, rails behind pickets ───────────────────────────

FENCE_Y = -4.10
for side, sx in (("L", -1), ("R", 1)):
    x0, x1 = sx * 0.72, sx * 3.45
    cx, span = (x0 + x1) / 2, abs(x1 - x0)
    for rz in (0.24, 0.58):
        box(f"Rail{side}{int(rz * 100)}", (cx, FENCE_Y + 0.055, rz),
            (span, 0.045, 0.09), pick(PLANKS), bevel=0.004)
    n = 13
    for i in range(n):
        px = x0 + (x1 - x0) * i / (n - 1)
        box(f"Picket{side}{i}", (px, FENCE_Y, 0.38),
            (0.095, 0.05, 0.78), pick(PLANKS),
            rot=(0, 0, rng.uniform(-0.02, 0.02)), bevel=0.006)
    for j, py in enumerate((x0, x1)):
        box(f"FencePost{side}{j}", (py, FENCE_Y, 0.44),
            (0.14, 0.14, 0.92), pick(PLANKS), bevel=0.008)

# gate leaning open on the right run
# ── props: woodpile, barrel, lantern ───────────────────────────────────────

for i in range(7):                       # stacked firewood against the left wall
    row, col = divmod(i, 4)
    cyl(f"Log{i}", (-half_w - 0.26, -0.55 + col * 0.24, 0.14 + row * 0.23),
        (0.21, 0.21, 0.52), pick(PLANKS), verts=9,
        rot=(0, math.radians(90), rng.uniform(0, 0.6)), smooth=False)

BRX, BRY = -0.95, -1.32
cyl("Barrel", (BRX, BRY, 0.34), (0.46, 0.46, 0.68), pick(PLANKS), verts=18)
for z in (0.16, 0.56):
    cyl(f"BarrelHoop{z}", (BRX, BRY, z), (0.485, 0.485, 0.05), MAT["metal"], verts=18)
cyl("BarrelLid", (BRX, BRY, 0.68), (0.44, 0.44, 0.03), pick(PLANKS), verts=18)

box("LanternBracket", (0.62, DY - 0.07, 1.92), (0.04, 0.16, 0.04), MAT["metal"])
box("Lantern", (0.62, DY - 0.15, 1.80), (0.11, 0.11, 0.18),
    new_mat("LanternGlass", (1.0, 0.88, 0.62), 0.20), bevel=0.015)
box("LanternTop", (0.62, DY - 0.15, 1.91), (0.14, 0.14, 0.04), MAT["metal"])

# ── vegetation ─────────────────────────────────────────────────────────────

def tree(x, y, scale):
    cyl("TreeTrunk", (x, y, 0.95 * scale), (0.30 * scale, 0.30 * scale, 1.9 * scale),
        pick(PLANKS), verts=8, smooth=False)
    for i in range(4):
        ang = rng.uniform(0, math.tau)
        blob(f"TreeCanopy{i}",
             (x + math.cos(ang) * 0.42 * scale, y + math.sin(ang) * 0.42 * scale,
              (2.05 + rng.uniform(-0.28, 0.44)) * scale),
             (1.85 * scale, 1.85 * scale, 1.45 * scale), pick(LEAVES), subdiv=2)
    blob("TreeTop", (x, y, 2.85 * scale), (1.25 * scale, 1.25 * scale, 1.0 * scale),
         pick(LEAVES), subdiv=2)


tree(-4.35, -2.30, 1.05)
tree(5.30, 3.15, 0.80)

for i, (x, y, s) in enumerate((
    (-2.35, -2.10, 0.42), (2.30, -2.20, 0.36),
    (-2.35, 2.05, 0.40), (2.15, 1.95, 0.44),
)):
    for j in range(3):
        a = rng.uniform(0, math.tau)
        blob(f"Bush{i}{j}",
             (x + math.cos(a) * 0.30 * s * 2, y + math.sin(a) * 0.30 * s * 2,
              (0.34 + j * 0.26) * s * 2),
             (s * 2.1, s * 2.1, s * 1.5), pick(LEAVES), subdiv=2)

# ── shutters: the signature farmhouse detail, fills the blank walls ───────

SHUTTER = new_mat("Shutter", (0.255, 0.300, 0.270), 0.85)


def shutter(name, x, y, z, width=0.30, height=0.94, axis="x"):
    """Board shutter with two battens, hinged flat against the wall."""
    if axis == "x":
        box(name, (x, y, z), (width, 0.055, height), SHUTTER, bevel=0.006)
        for dz in (-height / 2 + 0.12, height / 2 - 0.12):
            box(f"{name}{'Lo' if dz < 0 else 'Hi'}", (x, y, z + dz),
                (width - 0.04, 0.075, 0.07), SHUTTER, bevel=0.004)
    else:
        box(name, (x, y, z), (0.055, width, height), SHUTTER, bevel=0.006)
        for dz in (-height / 2 + 0.12, height / 2 - 0.12):
            box(f"{name}{'Lo' if dz < 0 else 'Hi'}", (x, y, z + dz),
                (0.075, width - 0.04, 0.07), SHUTTER, bevel=0.004)


# beside the two front windows and the two rear windows
for tag, y, sy in (("F", -half_d, -1), ("B", half_d, 1)):
    for i, u in ((0, -1.52), (1, 1.52)) if tag == "F" else ((0, -1.30), (1, 1.30)):
        for side in (-1, 1):
            shutter(f"Shutter{tag}{i}{'L' if side < 0 else 'R'}",
                    u + side * 0.62, y + sy * 0.05, 1.24)
# a shutter on each side of the side-wall windows
for tag, x in (("L", -half_w - 0.05), ("R", half_w + 0.05)):
    for side in (-1, 1):
        shutter(f"Shutter{tag}{'A' if side < 0 else 'B'}", x, 0.20 + side * 0.62, 1.24, axis="y")

# ── gable detail: apex beam + round vent ──────────────────────────────────

# ── texture bake, cached per material ─────────────────────────────────────
# Baking was 92% of a whole run (34 materials, ~3 min) even when nothing but
# geometry changed. Textures are keyed by a hash of the material graph, so a
# geometry-only edit reuses them from disk and costs under a second.

BAKE_CACHE = os.path.abspath(args.bake_cache)
BIG_SURFACE = {"Plaster", "Grass", "Dirt", "Shutter", "Iron", "TrimWood"}


def ensure_uv(obj):
    if obj.data.uv_layers:
        return
    bpy.ops.object.select_all(action="DESELECT")
    bpy.context.view_layer.objects.active = obj
    obj.select_set(True)
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.uv.smart_project(angle_limit=math.radians(66), island_margin=0.01)
    bpy.ops.object.mode_set(mode="OBJECT")


def material_signature(mat, size, objs=()):
    """Hash of the material graph *and* the objects that use it.

    The graph alone is not enough: smart UV unwraps each object into its own UV
    islands, so adding a new object means its faces can land on pixels the old
    bake left black. Keying on the object set makes new geometry invalidate only
    the materials it actually touches.
    """
    parts_objects = sorted(o.name for o in objs)
    parts = [mat.name, str(size), f"seed={args.seed}", "objects:" + "|".join(parts_objects)]
    for node in sorted(mat.node_tree.nodes, key=lambda n: n.name):
        parts.append(f"{node.bl_idname}:{node.name}")
        for inp in sorted(node.inputs, key=lambda i: i.name):
            if not hasattr(inp, "default_value"):
                continue
            try:
                value = tuple(round(float(x), 4) for x in inp.default_value)
            except TypeError:
                try:
                    value = round(float(inp.default_value), 4)
                except (TypeError, ValueError):
                    continue
            parts.append(f"{node.name}.{inp.name}={value}")
    for link in mat.node_tree.links:
        parts.append(f"{link.from_node.name}>{link.to_node.name}.{link.to_socket.name}")
    return hashlib.sha1("|".join(parts).encode()).hexdigest()[:16]


def ensure_textures(root_objs):
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = 8
    scene.render.bake.margin = 8
    os.makedirs(BAKE_CACHE, exist_ok=True)

    by_mat = {}
    for obj in root_objs:
        if obj.type != "MESH":
            continue
        ensure_uv(obj)
        for mat in obj.data.materials:
            if mat is not None:
                by_mat.setdefault(mat.name, (mat, []))[1].append(obj)

    baked = cached = 0
    for name, (mat, objs) in by_mat.items():
        size = 1024 if name in BIG_SURFACE else 512
        nodes = mat.node_tree.nodes
        path = os.path.join(BAKE_CACHE, f"{name}-{material_signature(mat, size, objs)}.png")

        node = next((n for n in nodes if n.type == "TEX_IMAGE" and n.name == "BAKE_TARGET"), None)
        if node is None:
            node = nodes.new("ShaderNodeTexImage")
            node.name = "BAKE_TARGET"

        if os.path.exists(path) and not args.force_bake:
            node.image = bpy.data.images.load(path, check_existing=True)
            cached += 1
        else:
            img = bpy.data.images.new(f"{name}Baked", size, size, alpha=False)
            img.colorspace_settings.name = "sRGB"
            node.image = img
            nodes.active = node
            bpy.ops.object.select_all(action="DESELECT")
            for obj in objs:
                obj.select_set(True)
            bpy.context.view_layer.objects.active = objs[0]
            bpy.ops.object.bake(type="DIFFUSE", pass_filter={"COLOR"}, use_clear=True)
            # the exporter only embeds images that exist as real files
            img.filepath_raw = path
            img.file_format = "PNG"
            img.save()
            baked += 1

        node.image.pack()
        node.interpolation = "Linear"
        bsdf = next(n for n in nodes if n.type == "BSDF_PRINCIPLED")
        for link in list(bsdf.inputs["Base Color"].links):
            mat.node_tree.links.remove(link)
        mat.node_tree.links.new(node.outputs["Color"], bsdf.inputs["Base Color"])

    bpy.ops.object.select_all(action="DESELECT")
    print(f"[bake] {baked} baked, {cached} reused from {os.path.relpath(BAKE_CACHE, OUT)}")


# ── lighting ──────────────────────────────────────────────────────────────

world = bpy.data.worlds.new("World")
scene.world = world
world.use_nodes = True
bg = next((n for n in world.node_tree.nodes if n.type == "BACKGROUND"), None)
if bg is None:
    bg = world.node_tree.nodes.new("ShaderNodeBackground")
    out = next((n for n in world.node_tree.nodes if n.type == "OUTPUT_WORLD"), None)
    if out is None:
        out = world.node_tree.nodes.new("ShaderNodeOutputWorld")
    world.node_tree.links.new(bg.outputs[0], out.inputs[0])
bg.inputs["Color"].default_value = (0.46, 0.60, 0.82, 1.0)
bg.inputs["Strength"].default_value = 0.5


def aim(obj, loc, target=(0, 0, 1.0)):
    obj.location = mathutils.Vector(loc)
    obj.rotation_euler = (mathutils.Vector(target) - obj.location).to_track_quat("-Z", "Y").to_euler()


bpy.ops.object.light_add(type="SUN")
sun = bpy.context.object
sun.data.energy = 2.3
sun.data.angle = math.radians(1.4)          # crisp but not razor shadows
sun.data.color = (1.0, 0.90, 0.76)
aim(sun, (-7.5, -9.0, 9.5), (0, -0.4, 1.0))   # front-left key: right wall in shade

bpy.ops.object.light_add(type="AREA")       # soft bounce under the porch roof
porch_fill = bpy.context.object
porch_fill.data.energy = 9
porch_fill.data.size = 1.3
porch_fill.data.color = (0.80, 0.86, 1.0)
porch_fill.location = (0, -half_d - 0.45, 2.25)
porch_fill.rotation_euler = (math.radians(180), 0, 0)

bpy.ops.object.light_add(type="AREA")       # cool sky bounce on the shadow side
fill = bpy.context.object
fill.data.energy = 180
fill.data.size = 9
fill.data.color = (0.72, 0.82, 1.0)
aim(fill, (9, 2, 6), (0, 0, 1.2))

# ── render ────────────────────────────────────────────────────────────────

VIEWS = {
    "three-quarter": (7.6, -11.4, 4.4),
    "front":         (0.0, -15.5, 3.6),
    "side":          (15.5, 0.8, 3.3),
    "back":          (5.9, 11.8, 4.2),
}
TARGET = mathutils.Vector((0, -0.95, 1.65))


def render_views(views, size, samples):
    scene.render.engine = "CYCLES"
    scene.cycles.samples = samples
    scene.cycles.use_denoising = True
    scene.cycles.device = "CPU"
    scene.cycles.max_bounces = 10
    scene.render.resolution_x = size
    scene.render.resolution_y = size
    scene.render.image_settings.file_format = "PNG"
    scene.view_settings.view_transform = "Standard"
    scene.view_settings.look = "None"
    scene.view_settings.exposure = 0.05

    if "Camera" in bpy.data.objects:
        cam = bpy.data.objects["Camera"]
    else:
        bpy.ops.object.camera_add()
        cam = bpy.context.object
        cam.name = "Camera"
        cam.data.lens = 54
        scene.camera = cam

    for view in views:
        cam.location = mathutils.Vector(VIEWS[view])
        cam.rotation_euler = (TARGET - cam.location).to_track_quat("-Z", "Y").to_euler()
        scene.render.filepath = os.path.join(OUT, f"{view}.png")
        bpy.ops.render.render(write_still=True)
        print(f"[render] {view}.png")


# ── export ────────────────────────────────────────────────────────────────

def export_scene():
    blend_path = os.path.join(OUT, "farmhouse.blend")
    bpy.ops.wm.save_as_mainfile(filepath=blend_path)
    print(f"[saved] {blend_path}")

    # renders need a big lawn, but the viewer auto-frames the bounding box:
    # hand the GLB a compact diorama base instead
    ground = bpy.data.objects.get("Ground")
    if ground is not None:
        ground.scale = (0.20, 0.20, 1.0)          # 60 m -> 12 m
        for name in [o.name for o in bpy.data.objects if o.name.startswith("LawnPatch")]:
            bpy.data.objects.remove(bpy.data.objects[name], do_unlink=True)
        print("[viewer] ground trimmed to 12 m, lawn patches removed")

    glb_path = os.path.join(OUT, "model.glb")
    bpy.ops.export_scene.gltf(
        filepath=glb_path,
        export_format="GLB",
        export_apply=True,
        export_materials="EXPORT",
        export_cameras=False,
        export_lights=False,
        export_yup=True,
    )
    print(f"[exported] {glb_path}")


# ── pipeline ──────────────────────────────────────────────────────────────

started = time.time()

if not args.no_bake:
    ensure_textures([o for o in bpy.data.objects if o.type == "MESH"])

if args.stage in ("all", "render"):
    render_views(args.view_list, args.res, args.samples)

if args.stage in ("all", "export"):
    export_scene()

print(f"[done] stage={args.stage} in {time.time() - started:.1f}s")
